use rusqlite::{Connection,params};use std::time::Instant;
fn main(){let db=std::env::temp_dir().join("k.db");println!("os {} arch {} temp db {}",std::env::consts::OS,std::env::consts::ARCH,db.display());let mut fails:Vec<String>=vec![];
 unsafe{rusqlite::ffi::sqlite3_auto_extension(Some(std::mem::transmute(sqlite_vec::sqlite3_vec_init as *const ())));}
 let n:usize=50000;let d=768;
 for e in ["","-wal","-shm"]{let _=std::fs::remove_file(format!("{}{}",db.display(),e));}
 let mut c=Connection::open(&db).unwrap();
 println!("{:?}",c.query_row("select sqlite_version()||' vec '||vec_version()",[],|r|r.get::<_,String>(0)).unwrap());
 c.execute_batch("pragma journal_mode=wal;create table files(file_id integer primary key,rel_path text unique);create table chunks(chunk_id integer primary key,file_id integer);
 create index ic on chunks(file_id);
 create virtual table fts using fts5(a,content='',contentless_delete=1,tokenize=\"unicode61 remove_diacritics 2 tokenchars '_'\");
 create virtual table v using vec0(chunk_id integer primary key, embedding float[768] distance_metric=cosine)").unwrap();
 c.execute("insert into fts(rowid,a) values(1,'parse_auth_header')",[]).unwrap();
 let del=c.execute("delete from fts where rowid=1",[]).unwrap();println!("contentless delete rows {}",del);if del!=1{fails.push(format!("contentless delete affected {del} rows, expected 1"));}
 let mut s:u64=88172645463325252;let mut rnd=||{s^=s<<13;s^=s>>7;s^=s<<17;(s>>40) as f32/8388608.0-1.0};
 let tx=c.transaction().unwrap();let mut vs=vec![];
 for i in 0..n{ let f=i/10;
  if i%10==0{let r=f%100;let p=if r==0{"rare/"}else if r<=10{"tenth/"}else{"rest/"};tx.execute("insert into files values(?,?)",params![f as i64+1,format!("{p}{f}.rs")]).unwrap();}
  tx.execute("insert into chunks values(?,?)",params![i as i64+1,f as i64+1]).unwrap();
  let v:Vec<f32>=(0..d).map(|_|rnd()).collect();
  let b:Vec<u8>=v.iter().flat_map(|x|x.to_le_bytes()).collect();
  tx.prepare_cached("insert into v values(?,?)").unwrap().execute(params![i as i64+1,b]).unwrap();vs.push(v);}
 tx.commit().unwrap();
 let q:Vec<f32>=(0..d).map(|_|rnd()).collect();let qb:Vec<u8>=q.iter().flat_map(|x|x.to_le_bytes()).collect();
 let cos=|v:&Vec<f32>|{let(mut a,mut b,mut e)=(0f32,0f32,0f32);for i in 0..d{a+=v[i]*q[i];b+=v[i]*v[i];e+=q[i]*q[i];}1.0-a/(b.sqrt()*e.sqrt())};
 for p in ["","tenth/","rare/","none/"]{
  let path=|i:usize|{let r=(i/10)%100;if r==0{"rare/"}else if r<=10{"tenth/"}else{"rest/"}};
  let mut t:Vec<(f32,i64)>=(0..n).filter(|&i|path(i).starts_with(p)).map(|i|(cos(&vs[i]),i as i64+1)).collect();t.sort_by(|a,b|a.partial_cmp(b).unwrap());
  let truth:Vec<i64>=t.iter().take(30).map(|x|x.1).collect();
  let run=|c:&Connection,sql:&str,k:i64,usep:bool|{let mut out=vec![];let mut ts=vec![];for _ in 0..7{let t=Instant::now();let mut st=c.prepare(sql).unwrap();
   out= if usep{st.query_map(params![qb,k,p],|r|r.get::<_,i64>(0)).unwrap().map(|x|x.unwrap()).collect::<Vec<_>>()}else{st.query_map(params![qb,k],|r|r.get::<_,i64>(0)).unwrap().map(|x|x.unwrap()).collect()};ts.push(t.elapsed().as_secs_f64()*1e3);}ts.sort_by(|a,b|a.partial_cmp(b).unwrap());(out,ts[3])};
  let(a,ta)=run(&c,"select chunk_id from v where embedding match ?1 and k=?2 and chunk_id in (select c.chunk_id from chunks c join files f using(file_id) where substr(f.rel_path,1,length(?3))=?3) order by distance",30,true);
  let ov=|x:&Vec<i64>|x.iter().filter(|y|truth.contains(y)).count();
  println!("prefix {:?} matching {} | IN: {} rows, {}/{} correct, {:.1} ms",p,t.len(),a.len(),ov(&a),truth.len(),ta);
  if a.len()!=truth.len()||ov(&a)!=truth.len(){fails.push(format!("prefix {:?}: IN returned {} rows, {}/{} correct",p,a.len(),ov(&a),truth.len()));}
  let(u,tu)=run(&c,"select chunk_id from v where embedding match ?1 and k=?2 order by distance",200,false);
  let g:Vec<i64>=u.into_iter().filter(|&i|path(i as usize-1).starts_with(p)).take(30).collect();
  println!("     overfetch k=200: {} rows, {}/{} correct, {:.1} ms",g.len(),ov(&g),truth.len(),tu);
 }
 if fails.is_empty(){println!("RESULT: PASS");}else{for f in &fails{println!("FAIL: {f}");}println!("RESULT: FAIL");std::process::exit(1);}
}
