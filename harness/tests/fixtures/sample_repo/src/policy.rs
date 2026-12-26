pub struct PolicyEngine {
    rules: Vec<Rule>,
}

impl PolicyEngine {
    pub fn evaluate(&self, request: &Request) -> Decision {
        for rule in &self.rules {
            if rule.matches(request) {
                return rule.decision;
            }
        }
        Decision::Deny
    }

    pub fn new() -> Self {
        PolicyEngine { rules: Vec::new() }
    }
}
