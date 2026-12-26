//! List Rust definitions with qualified names and 1-based inclusive line ranges.
//! Usage: defs <file.rs>...   Output: path<TAB>kind<TAB>name<TAB>start<TAB>end
fn text<'a>(n: tree_sitter::Node, s: &'a str) -> &'a str { &s[n.start_byte()..n.end_byte()] }
fn walk(n: tree_sitter::Node, s: &str, owner: Option<String>, path: &str) {
    let k = n.kind();
    let name = n.child_by_field_name("name").map(|x| text(x, s).to_string());
    let mut next_owner = owner.clone();
    match k {
        "impl_item" => {
            let ty = n.child_by_field_name("type").map(|t| text(t, s).split('<').next().unwrap().trim().to_string());
            next_owner = ty;
        }
        "trait_item" | "mod_item" => {
            if let Some(nm) = &name { println!("{path}\t{k}\t{nm}\t{}\t{}", n.start_position().row + 1, n.end_position().row + 1); }
            if k == "trait_item" { next_owner = name.clone(); }
        }
        "function_item" | "struct_item" | "enum_item" | "type_item" | "const_item" | "static_item" | "macro_definition" | "function_signature_item" | "union_item" => {
            if let Some(nm) = &name {
                let q = match (&owner, k) { (Some(o), "function_item" | "function_signature_item" | "const_item" | "type_item") => format!("{o}::{nm}"), _ => nm.clone() };
                println!("{path}\t{k}\t{q}\t{}\t{}", n.start_position().row + 1, n.end_position().row + 1);
            }
            if k == "function_item" { next_owner = owner.clone(); }
        }
        _ => {}
    }
    let mut c = n.walk();
    for x in n.children(&mut c) { walk(x, s, next_owner.clone(), path) }
}
fn main() {
    let mut p = tree_sitter::Parser::new();
    p.set_language(&tree_sitter_rust::LANGUAGE.into()).unwrap();
    for f in std::env::args().skip(1) {
        let s = match std::fs::read_to_string(&f) { Ok(s) => s, _ => continue };
        let t = p.parse(&s, None).unwrap();
        walk(t.root_node(), &s, None, &f);
    }
}
