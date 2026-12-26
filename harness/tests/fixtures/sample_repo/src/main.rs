mod auth;
mod lock;
mod policy;

fn main() {
    let engine = policy::PolicyEngine::new();
    let token = auth::parse_auth_header("Bearer abc");
    println!("{:?} {:?}", token, engine.evaluate(&Default::default()));
}
