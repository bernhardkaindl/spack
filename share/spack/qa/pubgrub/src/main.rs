// Copyright Spack Project Developers. See COPYRIGHT file for details.
//
// SPDX-License-Identifier: (Apache-2.0 OR MIT)

use pubgrub::{
    resolve, DefaultStringReporter, Dependencies, DependencyConstraints, DependencyProvider,
    DerivationTree, External, PackageResolutionStatistics, PubGrubError, Ranges, Reporter,
};
use serde::Deserialize;
use serde_json::json;
use std::cell::RefCell;
use std::collections::{BTreeMap, BTreeSet};
use std::io::{self, Write};
use std::ops::Bound::Included;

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
    type Priority = String;
    type Err = io::Error;

    fn prioritize(&self, name: &String, _: &Self::VS, _: &PackageResolutionStatistics) -> String {
        // Fixed order for reproducible backtracking experiments (b before a).
        name.clone()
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

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut domains = BTreeMap::new();
    let fixture = if std::env::args().nth(1).as_deref() == Some("--live") {
        domains.insert("root".to_string(), vec![0]);
        None
    } else {
        let input: Fixture = serde_json::from_reader(io::stdin().lock())?;
        input.validate()?;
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
    let mut result = match resolve(&input, "root".to_string(), 0u32) {
        Ok(solution) => json!({"status": "sat", "selected": solution}),
        Err(PubGrubError::NoSolution(tree)) => {
            json!({"status": "unsat", "diagnostic": DefaultStringReporter::report(&tree), "causes": input.causes(&tree)})
        }
        Err(error) => return Err(error.into()),
    };
    result["expanded"] = json!(input.expanded.into_inner());
    // Linux wait4 reports a forked Python parent's high-water mark even after exec.
    if std::env::args().nth(1).as_deref() == Some("--measure") {
        let status = std::fs::read_to_string("/proc/self/status")?;
        let peak = status
            .lines()
            .find_map(|line| line.strip_prefix("VmHWM:"))
            .and_then(|value| value.split_whitespace().next())
            .ok_or("missing VmHWM")?;
        result["peak_rss_kib"] = json!(peak.parse::<u64>()?);
    }
    if input.fixture.is_none() {
        result["protocol"] = json!(1);
    }
    println!("{result}");
    Ok(())
}
