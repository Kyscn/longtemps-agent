const result={electron:process.versions.electron,node:process.versions.node,platform:process.platform,arch:process.arch};
try{
 const {DatabaseSync}=require("node:sqlite");
 const db=new DatabaseSync(":memory:");
 result.sqlite=db.prepare("SELECT sqlite_version() AS v").get().v;
 db.exec("CREATE VIRTUAL TABLE terms USING fts5(body, tokenize='trigram')");
 db.prepare("INSERT INTO terms VALUES(?)").run("松桥面馆");
 const count=db.prepare("SELECT COUNT(*) AS n FROM terms WHERE terms MATCH ?");
 result.fts5={trigram_3:count.get("松桥面").n,trigram_2:count.get("松桥").n};
 db.exec("CREATE TABLE aliases(word TEXT PRIMARY KEY, target TEXT)");
 db.prepare("INSERT INTO aliases VALUES(?,?)").run("松桥","松桥面馆");
 result.two_char_alias=db.prepare("SELECT target FROM aliases WHERE word=?").get("松桥").target;
 db.close();
}catch(error){result.error=error.message;}
console.log(JSON.stringify(result));
