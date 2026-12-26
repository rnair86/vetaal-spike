/// Reads the Authorization header and returns the bearer token, if any.
pub fn parse_auth_header(value: &str) -> Option<&str> {
    let value = value.trim();
    value.strip_prefix("Bearer ")
}

pub fn header_names() -> &'static [&'static str] {
    &["Authorization", "Proxy-Authorization"]
}
