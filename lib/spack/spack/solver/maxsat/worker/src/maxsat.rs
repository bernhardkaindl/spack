// Copyright Spack Project Developers. See COPYRIGHT file for details.
//
// SPDX-License-Identifier: (Apache-2.0 OR MIT)

//! Incremental, core-guided optimization of Spack candidate graphs.

use super::{peak_rss_kib, Candidate, Fixture};
use cadical::Solver;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, HashMap};
use std::io::{self, BufRead, Read, Write};
use std::time::Instant;

// Priority, priced domain, non-default candidates, and imposing selections.
type VariantPrice = (usize, String, Vec<u32>, Vec<(String, u32)>, u64);

const PROTOCOL: u32 = 1;

#[test]
fn reject_incompatible_protocol_before_solving() {
    let frame = br#"{"protocol":0,"fixture":{"packages":{}},"objectives":[[]]}"#;
    let error = Request::parse(frame).err().expect("accepted protocol 0");
    assert!(error.to_string().contains("unsupported MaxSAT protocol"));
}

#[test]
fn sparse_candidate_ids_survive_dependencies_and_price_projections() {
    // ID 1 is absent from pkg, even though its second entry exists and is free.
    let request = Request::parse(
        br#"{
            "protocol":1,
            "fixture":{"packages":{
                "root":[{"id":0,"requires":[["input",[0,1]]]}],
                "input":[{"id":9},{"id":0,"requires":[["pkg",[1,19,4294967295]]]},
                         {"id":3},{"id":1}],
                "pkg":[{"id":4294967295},{"id":0},{"id":5},{"id":19},
                       {"id":11},{"id":42},{"id":8}]
            }},
            "price_roles":{"pkg":["root-pkg","dep-pkg",["input"]]},
            "objectives":[[["input",1,1]],
                          [["root-pkg",19,2],["root-pkg",4294967295,1],["dep-pkg",4294967295,7]]]
        }"#,
    )
    .unwrap();
    let mut optimizer = Optimizer::default();
    let mut domains = optimizer.encode(&request.fixture);
    let result = optimizer.optimize(&request, &mut domains, None).unwrap();
    assert_eq!(result["cost"], json!([0, 1]));
    assert_eq!(
        result["selected"],
        json!({"root": 0, "input": 0, "pkg": u32::MAX, "root-pkg": u32::MAX})
    );
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    protocol: u32,
    fixture: Fixture,
    objectives: Vec<Vec<(String, u32, u64)>>,
    // Two price-only projections of a domain, conditioned on any input being solved.
    #[serde(default)]
    price_roles: BTreeMap<String, (String, String, Vec<String>)>,
    #[serde(default)]
    variant_prices: Vec<VariantPrice>,
    // Live frames declare only new dense domains. The fixture contains edge additions.
    new_domains: Option<BTreeMap<String, u32>>,
    first_limit: Option<u64>,
    #[serde(default)]
    shrink: bool,
    #[serde(default)]
    cardinality: bool,
}

impl Request {
    fn parse(bytes: &[u8]) -> Result<Self, Box<dyn std::error::Error>> {
        let request: Self = serde_json::from_slice(bytes)?;
        if request.protocol != PROTOCOL {
            return Err(format!("unsupported MaxSAT protocol {}", request.protocol).into());
        }
        Ok(request)
    }

    fn accumulate(mut self, previous: Option<Self>) -> Result<Self, String> {
        let Some(sizes) = self.new_domains.take() else {
            return Ok(self);
        };
        if !self.fixture.lazy_cycle_checks
            || self.shrink
            || self.cardinality
            || self.first_limit.is_some()
        {
            return Err("unsupported live optimizer options".into());
        }
        let updates = std::mem::take(&mut self.fixture.packages);
        let mut priced = std::collections::BTreeSet::new();
        for (key, (root, dep, _)) in &self.price_roles {
            if !sizes.contains_key(key) {
                return Err(format!("role without new domain: {key}"));
            }
            priced.extend([root, dep]);
        }
        for additions in &self.objectives {
            if additions
                .iter()
                .any(|(key, _, _)| !sizes.contains_key(key) && !priced.contains(key))
            {
                return Err("prices must accompany a new domain".into());
            }
        }
        if let Some(mut old) = previous {
            if old.objectives.len() != self.objectives.len() {
                return Err("live objective levels changed".into());
            }
            for (prices, additions) in old.objectives.iter_mut().zip(self.objectives) {
                prices.extend(additions);
            }
            old.price_roles.extend(self.price_roles);
            old.variant_prices = self.variant_prices;
            self = old;
        }
        for (name, size) in sizes {
            if self.fixture.packages.contains_key(&name) || size > 8192 {
                return Err(format!("redefined or oversized live domain {name}"));
            }
            let domain = (0..size)
                .map(|id| Candidate {
                    id,
                    requires: Vec::new(),
                })
                .collect();
            self.fixture.packages.insert(name, domain);
        }
        for (name, changes) in updates {
            for candidate in changes {
                let parent = self
                    .fixture
                    .packages
                    .get_mut(&name)
                    .and_then(|domain| domain.get_mut(candidate.id as usize))
                    .ok_or_else(|| format!("unknown parent {name} {}", candidate.id))?;
                parent.requires.extend(candidate.requires);
            }
        }
        Ok(self)
    }
}

#[derive(Default)]
struct Optimizer {
    sat: Solver,
    variables: i32,
    solves: usize,
    cores: usize,
    largest_core: usize,
    probes: usize,
    removed: usize,
    levels: Vec<Value>,
}

#[derive(Clone)]
struct Domain {
    // ID order also determines clause order, which can break ties in the SAT model.
    entries: Vec<(u32, i32)>,
}

impl Domain {
    fn get(&self, id: &u32) -> Option<&i32> {
        // Live domains are dense. Offline fixtures may have sparse, unordered IDs.
        if let Some((key, lit)) = self.entries.get(*id as usize) {
            if key == id {
                return Some(lit);
            }
        }
        let i = self.entries.binary_search_by_key(id, |p| p.0).ok()?;
        Some(&self.entries[i].1)
    }

    fn project(&self, mut price: impl FnMut(i32) -> i32) -> Self {
        Self {
            entries: self
                .entries
                .iter()
                .map(|&(id, lit)| (id, price(lit)))
                .collect(),
        }
    }
}

impl std::ops::Index<&u32> for Domain {
    type Output = i32;

    fn index(&self, id: &u32) -> &i32 {
        self.get(id).expect("missing candidate in validated domain")
    }
}

type Domains<'a> = BTreeMap<&'a str, Domain>;
// Per priority, disjoint cores over original unit-price candidates, never SAT variables.
type Core = Vec<(String, u32)>;
type History = Vec<Vec<Core>>;

impl Optimizer {
    fn price_roles<'a>(
        &mut self,
        input: &'a Request,
        domains: &mut Domains<'a>,
        forbidden: &std::collections::BTreeSet<i32>,
    ) -> Result<(), String> {
        // A mandatory input whose alternatives have all been fixed false
        // is solved in every optimum, not just in the last SAT model.
        let mandatory = input.fixture.packages["root"]
            .iter()
            .find(|c| c.id == 0)
            .unwrap();
        let fixed: std::collections::BTreeSet<_> = mandatory
            .requires
            .iter()
            .filter(|(key, ids)| {
                ids.contains(&0)
                    && ids.iter().all(|id| {
                        *id == 0
                            || domains[key.as_str()]
                                .get(id)
                                .is_none_or(|lit| forbidden.contains(lit))
                    })
            })
            .map(|(key, _)| key)
            .collect();
        for (name, (root, dep, inputs)) in &input.price_roles {
            let mut solved = Vec::new();
            for key in inputs {
                let lit = domains
                    .get(key.as_str())
                    .and_then(|d| d.get(&0))
                    .ok_or_else(|| format!("unknown role input {key}"))?;
                solved.push(*lit);
            }
            if inputs.iter().any(|key| fixed.contains(key)) {
                let domain = domains.get(name.as_str()).ok_or("unknown price domain")?;
                let inactive = -domains["root"][&0];
                let prices = domain.project(|_| inactive);
                if domains.insert(root, domain.clone()).is_some()
                    || domains.insert(dep, prices).is_some()
                {
                    return Err(format!("duplicate price domain for {name}"));
                }
                continue;
            }
            let active = self.variable();
            for &lit in &solved {
                self.sat.add_clause([-lit, active]);
            }
            self.sat.add_clause(std::iter::once(-active).chain(solved));
            for (projection, role) in [(root, active), (dep, -active)] {
                let domain = domains
                    .get(name.as_str())
                    .ok_or_else(|| format!("unknown role domain {name}"))?;
                let prices = domain.project(|candidate| {
                    let price = self.variable();
                    self.sat.add_clause([-price, candidate]);
                    self.sat.add_clause([-price, role]);
                    self.sat.add_clause([-candidate, -role, price]);
                    price
                });
                if domains.insert(projection, prices).is_some() {
                    return Err(format!("duplicate price domain {projection}"));
                }
            }
        }
        Ok(())
    }

    fn variable(&mut self) -> i32 {
        self.variables += 1;
        self.variables
    }

    fn encode<'a>(&mut self, fixture: &'a Fixture) -> Domains<'a> {
        let mut domains = Domains::new();
        let mut parents: BTreeMap<&str, Vec<i32>> = BTreeMap::new();
        for (name, candidates) in &fixture.packages {
            let mut entries = Vec::with_capacity(candidates.len());
            let pairwise = candidates.len() <= 6;
            let mut prefix = None;
            for (i, candidate) in candidates.iter().enumerate() {
                let lit = self.variable();
                if pairwise {
                    for &(_, other) in &entries {
                        self.sat.add_clause([-other, -lit]);
                    }
                } else if let Some(previous) = prefix {
                    // At most one release: a selected entry excludes the entire prefix.
                    self.sat.add_clause([-previous, -lit]);
                    if i + 1 < candidates.len() {
                        let next = self.variable();
                        self.sat.add_clause([-previous, next]);
                        self.sat.add_clause([-lit, next]);
                        prefix = Some(next);
                    }
                } else {
                    prefix = Some(lit);
                }
                entries.push((candidate.id, lit));
                // Preserve ID order even for the pairwise clauses above.
                if pairwise || i + 1 == candidates.len() {
                    entries.sort_unstable_by_key(|p| p.0);
                }
            }
            domains.insert(name, Domain { entries });
        }
        self.sat.add_clause([domains["root"][&0]]);
        for (name, candidates) in &fixture.packages {
            let parent_domain = &domains[name.as_str()];
            for candidate in candidates.iter().filter(|c| !c.requires.is_empty()) {
                let parent = parent_domain[&candidate.id];
                for (child, allowed) in &candidate.requires {
                    let domain = &domains[child.as_str()];
                    self.sat.add_clause(
                        std::iter::once(-parent)
                            .chain(allowed.iter().filter_map(|id| domain.get(id).copied())),
                    );
                    parents.entry(child).or_default().push(parent);
                }
            }
        }
        // Support implies reachability once the selection is acyclic. The live
        // adapter checks even disconnected components before accepting a model.
        for (&name, domain) in &domains {
            if name != "root" {
                let support = parents.entry(name).or_default();
                for &(_, lit) in &domain.entries {
                    self.sat
                        .add_clause(std::iter::once(-lit).chain(support.iter().copied()));
                }
            }
        }
        domains
    }

    fn relax(&mut self, core: &[i32], weight: u64, penalties: &mut Vec<(i32, u64)>) {
        // The core must pay at least once. After charging that minimum, charge
        // each true literal following the first true one, i.e. exactly count-1.
        self.sat.add_clause(core.iter().copied());
        let mut prefix = core[0];
        for (i, &lit) in core.iter().enumerate().skip(1) {
            let extra = self.variable();
            self.sat.add_clause([-prefix, -lit, extra]);
            self.sat.add_clause([-extra, prefix]);
            self.sat.add_clause([-extra, lit]);
            penalties.push((extra, weight));
            if i + 1 < core.len() {
                let next = self.variable();
                self.sat.add_clause([-prefix, next]);
                self.sat.add_clause([-lit, next]);
                self.sat.add_clause([-next, prefix, lit]);
                prefix = next;
            }
        }
    }

    fn shrink(&mut self, core: &mut Vec<usize>, penalties: &[(i32, u64)]) -> Result<(), String> {
        // Only a proof allows deletion. A probe that runs out of conflicts
        // leaves the previously proven core valid.
        let original = core.len();
        let mut position = 0;
        for _ in 0..8 {
            if position >= core.len() || core.len() <= 2 {
                break;
            }
            self.sat
                .set_limit("conflicts", 64)
                .map_err(|e| e.to_string())?;
            self.probes += 1;
            let skip = core[position];
            let trial = core
                .iter()
                .filter(|&&i| i != skip)
                .map(|&i| -penalties[i].0);
            if self.sat.solve_with(trial) == Some(false) {
                core.retain(|&i| i != skip && self.sat.failed(-penalties[i].0));
                position = 0;
            } else {
                position += 1;
            }
        }
        self.removed += original - core.len();
        Ok(())
    }

    // Unary totalizer: if at least k inputs hold, output[k-1] must hold.
    // Only upper bounds are queried, so the reverse implications are unnecessary.
    fn totalizer(&mut self, inputs: &[i32]) -> Vec<i32> {
        if inputs.len() == 1 {
            return inputs.to_vec();
        }
        let (left, right) = inputs.split_at(inputs.len() / 2);
        let left = self.totalizer(left);
        let right = self.totalizer(right);
        let out: Vec<_> = inputs.iter().map(|_| self.variable()).collect();
        for pair in out.windows(2) {
            self.sat.add_clause([-pair[1], pair[0]]);
        }
        for side in [&left, &right] {
            for (i, &lit) in side.iter().enumerate() {
                self.sat.add_clause([-lit, out[i]]);
            }
        }
        for (i, &a) in left.iter().enumerate() {
            for (j, &b) in right.iter().enumerate() {
                self.sat.add_clause([-a, -b, out[i + j + 1]]);
            }
        }
        out
    }

    // Prove a batch by asking whether ANY old core can now be entirely false.
    // A changed domain, parent support or earlier optimum can invalidate even
    // a core whose own prices and candidate IDs have not changed.
    fn replay(
        &mut self,
        history: &mut Vec<Core>,
        domains: &Domains,
        originals: &HashMap<i32, (&String, &u32)>,
        penalties: &mut Vec<(i32, u64)>,
    ) -> Result<u64, String> {
        let mut pending = Vec::new();
        for core in std::mem::take(history) {
            let lits: Option<Vec<_>> = core
                .iter()
                .map(|(name, id)| {
                    let lit = domains.get(name.as_str())?.get(id)?;
                    originals.contains_key(lit).then_some(*lit)
                })
                .collect();
            if let Some(lits) = lits {
                let witness = self.variable();
                for &lit in &lits {
                    self.sat.add_clause([-witness, -lit]);
                }
                pending.push((core, lits, witness));
            }
        }
        // Bound the overhead when a restart invalidates many cores.
        for _ in 0..3 {
            if pending.is_empty() {
                break;
            }
            let check = self.variable();
            self.sat
                .add_clause(std::iter::once(-check).chain(pending.iter().map(|p| p.2)));
            self.solves += 1;
            if !self
                .sat
                .solve_with([check])
                .ok_or("interrupted core replay")?
            {
                self.sat.add_clause([-check]);
                let mut paid = vec![false; self.variables as usize + 1];
                for (_, lits, _) in &pending {
                    for &lit in lits {
                        paid[lit as usize] = true;
                    }
                }
                penalties.retain(|&(lit, _)| !paid[lit as usize]);
                for (core, lits, _) in pending {
                    self.relax(&lits, 1, penalties);
                    history.push(core);
                }
                return Ok(history.len() as u64);
            }
            pending
                .retain(|(_, lits, _)| lits.iter().any(|&lit| self.sat.value(lit) == Some(true)));
            self.sat.add_clause([-check]);
        }
        Ok(0)
    }

    fn optimize<'a>(
        &mut self,
        input: &'a Request,
        domains: &mut Domains<'a>,
        mut history: Option<&mut History>,
    ) -> Result<Value, String> {
        let mut costs = Vec::new();
        if input
            .variant_prices
            .iter()
            .any(|p| p.0 >= input.objectives.len())
        {
            return Err("invalid variant priority".into());
        }
        let mut roles_pending = !input.price_roles.is_empty();
        let inactive = -domains["root"][&0];
        let mut forbidden = std::collections::BTreeSet::new();
        for (level, prices) in input.objectives.iter().enumerate() {
            let start = Instant::now();
            // Coverage does not need the candidate price gates. Add them only
            // after earlier optima have restricted the active input choices.
            if roles_pending
                && (level + 1 == input.objectives.len()
                    || input.variant_prices.iter().any(|p| p.0 == level)
                    || prices
                        .iter()
                        .any(|(key, _, _)| !domains.contains_key(key.as_str())))
            {
                self.price_roles(input, domains, &forbidden)?;
                roles_pending = false;
            }
            let calls = self.solves;
            let probes = self.probes;
            let cores = self.cores;
            let mut next = BTreeMap::new();
            let mut penalties = Vec::new();
            let mut originals = HashMap::new();
            let mut conditional = false;
            for (_, name, ids, sources, weight) in
                input.variant_prices.iter().filter(|p| p.0 == level)
            {
                if *weight == 0 {
                    return Err("zero variant weight".into());
                }
                conditional = true;
                let domain = domains.get(name.as_str()).ok_or("unknown variant domain")?;
                let mut imposed = Vec::new();
                for (key, id) in sources {
                    imposed.push(
                        *domains
                            .get(key.as_str())
                            .and_then(|d| d.get(id))
                            .ok_or("unknown variant source")?,
                    );
                }
                let charge = self.variable();
                let mut choices = vec![-charge];
                for id in ids {
                    let candidate = *domain.get(id).ok_or("unknown variant candidate")?;
                    choices.push(candidate);
                    self.sat.add_clause(
                        [-candidate, charge]
                            .into_iter()
                            .chain(imposed.iter().copied()),
                    );
                }
                self.sat.add_clause(choices);
                for source in imposed {
                    self.sat.add_clause([-charge, -source]);
                }
                penalties.push((charge, *weight));
            }
            let unit = history.is_some() && !conditional && prices.iter().all(|p| p.2 == 1);
            for (name, id, weight) in prices {
                let lit = domains
                    .get(name.as_str())
                    .and_then(|domain| domain.get(id))
                    .ok_or_else(|| format!("unknown cost candidate: {name} {id}"))?;
                if *weight > 0 {
                    if *lit == inactive {
                        continue;
                    }
                    penalties.push((*lit, *weight));
                }
                if unit {
                    originals.insert(*lit, (name, id));
                }
            }
            let mut lower = 0u64;
            let mut saved = Vec::new();
            if let Some(levels) = history.as_mut() {
                let old = std::mem::take(&mut levels[level]);
                if unit && originals.len() == penalties.len() {
                    saved = old;
                    lower = self.replay(&mut saved, domains, &originals, &mut penalties)?;
                } else {
                    originals.clear();
                }
            }
            let retained = lower;
            let failure = loop {
                self.solves += 1;
                let assumptions = penalties.iter().map(|&(lit, _)| -lit);
                if self
                    .sat
                    .solve_with(assumptions)
                    .ok_or("interrupted SAT solve")?
                {
                    // Fix only the optimum, not this model's choices among ties.
                    if level + 1 < input.objectives.len() {
                        for &(lit, _) in &penalties {
                            if roles_pending {
                                forbidden.insert(lit);
                            }
                            self.sat.add_clause([-lit]);
                        }
                    }
                    costs.push(lower);
                    break None;
                }
                let mut failed: Vec<_> = (0..penalties.len())
                    .filter(|&i| self.sat.failed(-penalties[i].0))
                    .collect();
                if input.shrink {
                    self.shrink(&mut failed, &penalties)?;
                }
                let Some(weight) = failed.iter().map(|&i| penalties[i].1).min() else {
                    break Some(json!({"status": "unsat", "reason": "hard"}));
                };
                self.cores += 1;
                self.largest_core = self.largest_core.max(failed.len());
                lower = lower.checked_add(weight).ok_or("objective overflow")?;
                if level == 0 && input.first_limit.is_some_and(|cap| lower > cap) {
                    break Some(json!({"status": "unsat", "reason": "cap", "lower": lower}));
                }
                let mut core = Vec::with_capacity(failed.len());
                for i in failed {
                    let (lit, cost) = &mut penalties[i];
                    core.push(*lit);
                    *cost -= weight;
                    if *cost == 0 {
                        if let Some(bound) = next.remove(lit) {
                            penalties.push(bound);
                        }
                    }
                }
                penalties.retain(|&(_, cost)| cost > 0);
                if core.iter().all(|lit| originals.contains_key(lit)) {
                    saved.push(
                        core.iter()
                            .map(|lit| {
                                let (name, id) = originals[lit];
                                (name.clone(), *id)
                            })
                            .collect(),
                    );
                }
                if input.cardinality && core.len() > 1 {
                    self.sat.add_clause(core.iter().copied());
                    let bounds = self.totalizer(&core);
                    // One violation is already paid. Activate the next bound
                    // only when the current bound's full weight is exhausted.
                    penalties.push((bounds[1], weight));
                    for pair in bounds[1..].windows(2) {
                        next.insert(pair[0], (pair[1], weight));
                    }
                } else {
                    self.relax(&core, weight, &mut penalties);
                }
            };
            if let Some(levels) = history.as_mut() {
                levels[level] = saved;
            }
            self.levels.push(json!({
                "retained": retained,
                "seconds": start.elapsed().as_secs_f64(),
                "calls": self.solves - calls,
                "shrink_probes": self.probes - probes,
                "cores": self.cores - cores,
            }));
            if let Some(result) = failure {
                return Ok(result);
            }
        }
        let mut selected = BTreeMap::new();
        for (&name, domain) in domains.iter() {
            for &(id, lit) in &domain.entries {
                if self.sat.value(lit) == Some(true) {
                    selected.insert(name, id);
                }
            }
        }
        Ok(json!({"status": "optimal", "selected": selected, "cost": costs}))
    }
}

fn solve(
    request: &Request,
    history: Option<&mut History>,
) -> Result<Value, Box<dyn std::error::Error>> {
    request.fixture.validate()?;
    if request.objectives.is_empty() {
        return Err("expected at least one objective".into());
    }
    let start = Instant::now();
    let mut optimizer = Optimizer::default();
    let mut domains = optimizer.encode(&request.fixture);
    let setup = start.elapsed();
    let mut result = optimizer.optimize(request, &mut domains, history)?;
    result["protocol"] = json!(PROTOCOL);
    result["optimize_s"] = json!((start.elapsed() - setup).as_secs_f64());
    result["encode_s"] = json!(setup.as_secs_f64());
    result["sat_calls"] = json!(optimizer.solves);
    result["shrink_probes"] = json!(optimizer.probes);
    result["removed"] = json!(optimizer.removed);
    result["levels"] = Value::Array(optimizer.levels);
    result["cores"] = json!(optimizer.cores);
    result["largest_core"] = json!(optimizer.largest_core);
    result["variables"] = json!(optimizer.variables);
    result["solver"] = json!(optimizer.sat.signature());
    result["peak_rss_kib"] = json!(peak_rss_kib()?);
    Ok(result)
}

pub(super) fn run(stream: bool) -> Result<(), Box<dyn std::error::Error>> {
    let mut input = io::stdin().lock();
    let mut bytes = Vec::new();
    if stream {
        let mut previous = None;
        let mut history = History::new();
        let mut output = io::stdout().lock();
        while input.read_until(b'\n', &mut bytes)? != 0 {
            let frame = Request::parse(&bytes)?;
            let live = frame.new_domains.is_some();
            // A full declaration including root starts a new domain epoch.
            if frame
                .new_domains
                .as_ref()
                .is_some_and(|sizes| sizes.contains_key("root"))
            {
                previous = None;
            }
            let request = frame.accumulate(previous)?;
            if !live || history.len() != request.objectives.len() {
                history.clear();
                history.resize_with(request.objectives.len(), Vec::new);
            }
            writeln!(output, "{}", solve(&request, live.then_some(&mut history))?)?;
            previous = live.then_some(request);
            output.flush()?;
            bytes.clear();
        }
    } else {
        input.read_to_end(&mut bytes)?;
        let request = Request::parse(&bytes)?;
        if request.new_domains.is_some() {
            return Err("live deltas require --maxsat-stream".into());
        }
        println!("{}", solve(&request, None)?);
    }
    Ok(())
}
