// Copyright Spack Project Developers. See COPYRIGHT file for details.
//
// SPDX-License-Identifier: (Apache-2.0 OR MIT)

use pubgrub::{
    resolve, DefaultStringReporter, Dependencies, DependencyConstraints, DependencyProvider,
    DerivationTree, External, PackageResolutionStatistics, PubGrubError, Ranges, Reporter,
};
use serde::ser::{SerializeMap, Serializer};
use serde::Deserialize;
use serde_json::json;
use std::cell::RefCell;
use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, Read, Write};
use std::ops::Bound::Included;
use std::time::{Duration, Instant};

#[cfg(feature = "maxsat")]
mod maxsat;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Candidate {
    id: u32,
    #[serde(default)]
    requires: Vec<(String, Vec<u32>)>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Fixture {
    packages: BTreeMap<String, Vec<Candidate>>,
    #[serde(default)]
    lazy_cycle_checks: bool,
}

impl Fixture {
    fn validate(&self) -> Result<(), String> {
        if !matches!(
            self.packages.get("root").map(Vec::as_slice),
            Some([Candidate { id: 0, .. }])
        ) {
            return Err("expected a single synthetic root at ID 0".into());
        }
        for (name, candidates) in &self.packages {
            let mut ids = BTreeSet::new();
            for candidate in candidates {
                if !ids.insert(candidate.id) {
                    return Err(format!("duplicate ID for {name}"));
                }
                for (child, _) in &candidate.requires {
                    if !self.packages.contains_key(child) || child == name || child == "root" {
                        return Err(format!("invalid dependency: {name} -> {child}"));
                    }
                }
            }
        }
        // The live adapter cuts cycles in the selected graph between solves.
        if self.lazy_cycle_checks {
            return Ok(());
        }
        // Offline fixtures must be DAGs even before selecting variants.
        let mut done = BTreeSet::new();
        while done.len() != self.packages.len() {
            let before = done.len();
            for (name, candidates) in &self.packages {
                if candidates
                    .iter()
                    .all(|c| c.requires.iter().all(|(child, _)| done.contains(child)))
                {
                    done.insert(name);
                }
            }
            if done.len() == before {
                return Err("cyclic fixture is unsupported".into());
            }
        }
        Ok(())
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Expansion {
    protocol: u32,
    request: usize,
    domains: BTreeMap<String, Vec<u32>>,
    requires: Vec<(String, Vec<u32>)>,
    unavailable: Option<String>,
}

struct Provider {
    fixture: Option<Fixture>,
    domains: RefCell<BTreeMap<String, Vec<u32>>>,
    expanded: RefCell<Vec<(String, u32)>>,
}

impl Provider {
    fn expand(&self, name: &str, id: u32) -> io::Result<Expansion> {
        let request = self.expanded.borrow().len();
        println!(
            "{}",
            json!({"protocol":1, "request":request, "expand":[name,id]})
        );
        io::stdout().flush()?;
        let mut line = String::new();
        io::stdin().read_line(&mut line)?;
        let reply: Expansion = serde_json::from_str(&line)?;
        if reply.protocol != 1 || reply.request != request {
            return Err(io::Error::other("mismatched metadata response"));
        }
        Ok(reply)
    }

    fn causes(
        &self,
        tree: &DerivationTree<String, Ranges<u32>, String>,
    ) -> BTreeSet<(String, u32, Option<String>)> {
        let mut leaves = BTreeSet::new();
        let mut seen = BTreeSet::new();
        let mut pending = vec![tree];
        while let Some(node) = pending.pop() {
            let (parent, range, child) = match node {
                DerivationTree::Derived(d) => {
                    if d.shared_id.is_none_or(|id| seen.insert(id)) {
                        pending.extend([d.cause1.as_ref(), d.cause2.as_ref()]);
                    }
                    continue;
                }
                DerivationTree::External(External::FromDependencyOf(p, r, c, _)) => {
                    (p, r, Some(c.clone()))
                }
                DerivationTree::External(External::Custom(p, r, _)) => (p, r, None),
                _ => continue,
            };
            for (p, id) in self.expanded.borrow().iter() {
                if parent == p && range.contains(id) {
                    leaves.insert((p.clone(), *id, child.clone()));
                }
            }
        }
        leaves
    }
}

impl DependencyProvider for Provider {
    type P = String;
    type V = u32;
    type VS = Ranges<u32>;
    type M = String;
    type Priority = (Option<Reverse<usize>>, String);
    type Err = io::Error;

    fn prioritize(
        &self,
        name: &String,
        _: &Self::VS,
        _: &PackageResolutionStatistics,
    ) -> Self::Priority {
        // All objective keys are mandatory from the root. Decide them in priority
        // order before any ordinary key, including after a backjump.
        let objective = self
            .fixture
            .as_ref()
            .and_then(|_| name.strip_prefix("@objective:")?.parse().ok().map(Reverse));
        (objective, name.clone())
    }

    fn choose_version(&self, name: &String, allowed: &Self::VS) -> io::Result<Option<u32>> {
        // Domain order encodes preference, independently of ID order.
        Ok(self.domains.borrow()[name]
            .iter()
            .copied()
            .find(|id| allowed.contains(id)))
    }

    fn get_dependencies(
        &self,
        name: &String,
        id: &u32,
    ) -> io::Result<Dependencies<String, Self::VS, String>> {
        self.expanded.borrow_mut().push((name.clone(), *id));
        let requires = if let Some(fixture) = &self.fixture {
            fixture.packages[name]
                .iter()
                .find(|c| c.id == *id)
                .unwrap()
                .requires
                .clone()
        } else {
            let reply = self.expand(name, *id)?;
            let mut domains = self.domains.borrow_mut();
            for (key, domain) in reply.domains {
                if domains.insert(key, domain).is_some() {
                    return Err(io::Error::other("candidate domain redefined"));
                }
            }
            if let Some(reason) = reply.unavailable {
                return Ok(Dependencies::Unavailable(reason));
            }
            reply.requires
        };
        let mut deps = DependencyConstraints::<String, Self::VS>::default();
        for (child, ids) in &requires {
            if child == name || child == "root" || !self.domains.borrow().contains_key(child) {
                return Err(io::Error::other("invalid child domain"));
            }
            let allowed: Ranges<u32> = ids.iter().map(|&id| (Included(id), Included(id))).collect();
            let entry = deps.entry(child.clone()).or_insert_with(Ranges::full);
            *entry = entry.intersection(&allowed);
            if entry.is_empty() {
                return Ok(Dependencies::Unavailable(format!(
                    "no common candidate for {child}"
                )));
            }
        }
        Ok(Dependencies::Available(deps))
    }
}

fn peak_rss_kib() -> Result<u64, Box<dyn std::error::Error>> {
    // Linux wait4 can include a forked Python parent's pre-exec peak.
    let status = std::fs::read_to_string("/proc/self/status")?;
    let peak = status
        .lines()
        .find_map(|line| line.strip_prefix("VmHWM:"))
        .and_then(|value| value.split_whitespace().next())
        .ok_or("missing VmHWM")?;
    Ok(peak.parse()?)
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mode = std::env::args().nth(1);
    if matches!(mode.as_deref(), Some("--maxsat" | "--maxsat-stream")) {
        #[cfg(feature = "maxsat")]
        return maxsat::run(mode.as_deref() == Some("--maxsat-stream"));
        #[cfg(not(feature = "maxsat"))]
        return Err("rebuild the QA worker with --features maxsat".into());
    }
    let start = Instant::now();
    let mut read = Duration::ZERO;
    let mut parse = Duration::ZERO;
    let mut validate = Duration::ZERO;
    let mut domains = BTreeMap::new();
    let fixture = if mode.as_deref() == Some("--live") {
        domains.insert("root".to_string(), vec![0]);
        None
    } else {
        let mut bytes = Vec::new();
        io::stdin().lock().read_to_end(&mut bytes)?;
        read = start.elapsed();
        let input: Fixture = serde_json::from_slice(&bytes)?;
        parse = start.elapsed() - read;
        input.validate()?;
        validate = start.elapsed() - read - parse;
        for (name, candidates) in &input.packages {
            domains.insert(name.clone(), candidates.iter().map(|c| c.id).collect());
        }
        Some(input)
    };
    let input = Provider {
        fixture,
        domains: RefCell::new(domains),
        expanded: RefCell::default(),
    };
    let setup = start.elapsed() - read - parse - validate;
    let start = Instant::now();
    let answer = resolve(&input, "root".to_string(), 0u32);
    let search = start.elapsed();
    let mut report = Duration::ZERO;
    let mut causes = Duration::ZERO;
    let mut result = match answer {
        Ok(solution) => json!({"status": "sat", "selected": solution}),
        Err(PubGrubError::NoSolution(tree)) => {
            let start = Instant::now();
            let diagnostic = DefaultStringReporter::report(&tree);
            report = start.elapsed();
            let start = Instant::now();
            let leaves = input.causes(&tree);
            causes = start.elapsed();
            json!({"status": "unsat", "diagnostic": diagnostic, "causes": leaves})
        }
        Err(error) => return Err(error.into()),
    };
    result["expanded"] = json!(input.expanded.into_inner());
    if mode.as_deref() == Some("--measure") {
        let build = start.elapsed() - search - report - causes;
        result["read_s"] = json!(read.as_secs_f64());
        result["parse_s"] = json!(parse.as_secs_f64());
        result["validate_s"] = json!(validate.as_secs_f64());
        result["setup_s"] = json!(setup.as_secs_f64());
        result["search_s"] = json!(search.as_secs_f64());
        result["report_s"] = json!(report.as_secs_f64());
        result["causes_s"] = json!(causes.as_secs_f64());
        result["result_s"] = json!(build.as_secs_f64());
        result["peak_rss_kib"] = json!(peak_rss_kib()?);

        // Append the timing to the same JSON object without serializing the answer twice.
        let start = Instant::now();
        let mut bytes = Vec::new();
        let mut serializer = serde_json::Serializer::new(&mut bytes);
        let mut fields = serializer.serialize_map(None)?;
        for (name, value) in result.as_object().unwrap() {
            fields.serialize_entry(name, value)?;
        }
        fields.serialize_entry("serialize_s", &start.elapsed().as_secs_f64())?;
        fields.end()?;
        bytes.push(b'\n');
        io::stdout().lock().write_all(&bytes)?;
        return Ok(());
    }
    if input.fixture.is_none() {
        result["protocol"] = json!(1);
    }
    println!("{result}");
    Ok(())
}
