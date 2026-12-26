use std::time::{Instant,Duration};use sha2::{Digest,Sha256};use rusqlite::{Connection,params};
fn walk(n:tree_sitter::Node,out:&mut Vec<(usize,usize)>){let k=n.kind();if (k=="function_item"||k=="struct_item"||k=="enum_item")&&n.end_byte()>n.start_byte(){out.push((n.start_byte(),n.end_byte()));return;}let mut c=n.walk();for x in n.children(&mut c){walk(x,out)}}
fn main(){let root=std::env::args().nth(1).unwrap();
 let t=Instant::now();let bpe=tiktoken_rs::o200k_base().unwrap();let init=t.elapsed();
 let t=Instant::now();let files:Vec<_>=ignore::Walk::new(&root).filter_map(|e|e.ok()).filter(|e|e.path().extension().map_or(false,|x|x=="rs")).map(|e|e.into_path()).collect();let tw=t.elapsed();
 let t=Instant::now();for f in &files{std::hint::black_box(std::fs::metadata(f).unwrap());}let ts=t.elapsed();
 let mut p=tree_sitter::Parser::new();p.set_language(&tree_sitter_rust::LANGUAGE.into()).unwrap();
 let(mut tr,mut th,mut tp,mut tb,mut tf,mut th4)=(Duration::ZERO,Duration::ZERO,Duration::ZERO,Duration::ZERO,Duration::ZERO,Duration::ZERO);
 let db=std::env::temp_dir().join("p.db");let _=std::fs::remove_file(&db);let mut c=Connection::open(&db).unwrap();c.execute_batch("pragma journal_mode=wal;pragma synchronous=normal;create table ch(id integer primary key,code text);create virtual table f using fts5(a,content='',contentless_delete=1)").unwrap();
 let tx=c.transaction().unwrap();let mut cnt=vec![];
 for f in &files{let t=Instant::now();let s=match std::fs::read_to_string(f){Ok(s)=>s,_=>continue};tr+=t.elapsed();
  let t=Instant::now();std::hint::black_box(Sha256::digest(s.as_bytes()));th+=t.elapsed();
  let t=Instant::now();let tree=p.parse(&s,None).unwrap();let mut o=vec![];walk(tree.root_node(),&mut o);tp+=t.elapsed();
  for(a,b)in o{let x=&s[a..b];let t=Instant::now();let k=bpe.encode_ordinary(x).len();tb+=t.elapsed();let t=Instant::now();let h=x.len()/4;th4+=t.elapsed();cnt.push((k,h));
   let t=Instant::now();tx.prepare_cached("insert into ch(code) values(?)").unwrap().execute([x]).unwrap();let id=tx.last_insert_rowid();tx.prepare_cached("insert into f(rowid,a) values(?,?)").unwrap().execute(params![id,x]).unwrap();tf+=t.elapsed();}}
 let t=Instant::now();tx.commit().unwrap();tf+=t.elapsed();
 let ms=|d:Duration|d.as_secs_f64()*1e3;
 println!("{root}: files {} chunks {} | walk {:.0} stat-all {:.1} read {:.0} sha {:.0} parse {:.0} BPE {:.0} (init {:.0}) sqlite {:.0} ms",files.len(),cnt.len(),ms(tw),ms(ts),ms(tr),ms(th),ms(tp),ms(tb),ms(init),ms(tf));
 for div in [3.0,3.5,4.0,4.5]{let mut r:Vec<f64>=cnt.iter().filter(|x|x.0>=20).map(|x|x.1 as f64*4.0/div/x.0 as f64).collect();r.sort_by(|a,b|a.partial_cmp(b).unwrap());let q=|p:f64|r[(r.len() as f64*p) as usize];
 // pack: consecutive pseudo-random chunks to a 4000 estimated budget, measure true tokens
 let mut worst=0usize;let mut sums=vec![];let mut i=7usize;for _ in 0..2000{let(mut e,mut a)=(0.0,0usize);for _ in 0..30{i=(i*1103515245+12345)%2147483648;let x=cnt[i%cnt.len()];let ee=x.1 as f64*4.0/div;if e+ee<=4000.0{e+=ee;a+=x.0}}if e>3000.0{sums.push(a);worst=worst.max(a)}}sums.sort();
 println!("  bytes/{div}: est/true p5 {:.2} p50 {:.2} p95 {:.2}; packs to 4000 est -> true median {} p95 {} max {}",q(0.05),q(0.5),q(0.95),sums[sums.len()/2],sums[sums.len()*95/100],worst);}
 let t=Instant::now();for f in files.iter().take(10){std::hint::black_box(Sha256::digest(std::fs::read(f).unwrap()));}let a=t.elapsed();let t=Instant::now();for f in files.iter().take(10){std::hint::black_box(std::fs::metadata(f).unwrap());}println!("  10 files: read+sha {:.3} ms, stat {:.3} ms",ms(a),ms(t.elapsed()));
}
