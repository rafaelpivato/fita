import React,{useEffect,useState} from "react";

export type MusicAsset={id:string;name:string;duration_ms:number;size_bytes:number;mime_type:string};
const url=(path:string)=>new URL(path,document.baseURI).href;
export function MusicLibrary({csrf,onChange}:{csrf:string;onChange:(assets:MusicAsset[])=>void}){
 const [assets,setAssets]=useState<MusicAsset[]>([]);
 const [file,setFile]=useState<File|null>(null);
 const [authorized,setAuthorized]=useState(false);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const [notice,setNotice]=useState("");
 async function refresh(){
  const response=await fetch(url("api/music"),{credentials:"same-origin"});
  if(!response.ok)throw new Error("Could not load the music library ("+response.status+")");
  const data=await response.json() as {music:MusicAsset[]};
  setAssets(data.music);onChange(data.music);
 }
 useEffect(()=>{void refresh().catch(e=>setError(e.message))},[csrf]);
 async function upload(e:React.FormEvent<HTMLFormElement>){
  e.preventDefault();if(!file||!authorized)return;
  const form=e.currentTarget;setBusy(true);setError("");setNotice("");
  try{
   const data=new FormData();data.append("file",file);data.append("authorized","true");
   const response=await fetch(url("api/music"),{method:"POST",credentials:"same-origin",headers:{"X-CSRFToken":csrf},body:data});
   const result=await response.json().catch(()=>({error:"Unexpected response"}));
   if(!response.ok)throw new Error(result.error||"Upload failed");
   setFile(null);setAuthorized(false);form.reset();await refresh();setNotice("Added to the local music library.");
  }catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 return <section className="panel music-library">
  <div className="job-head"><h2>Music library</h2><button className="quiet" disabled={busy} onClick={()=>void refresh().catch(e=>setError(e.message))}>Refresh</button></div>
  <p>Upload local audio that you have permission to use. Music is shared across your projects; adding it to an edit is optional.</p>
  {error&&<p role="alert" className="error">{error}</p>}
  {notice&&<p role="status">{notice}</p>}
  <form onSubmit={upload}>
   <label htmlFor="audioUpload">Audio file</label>
   <input type="file" id="audioUpload" accept="audio/*,.mp3,.wav,.m4a,.aac,.flac,.ogg,.opus,.mka" required disabled={busy} onChange={e=>setFile(e.target.files?.[0]||null)}/>
   <label className="authorization"><input type="checkbox" checked={authorized} required disabled={busy} onChange={e=>setAuthorized(e.target.checked)}/> I have permission to use this audio.</label>
   <button disabled={busy||!file||!authorized}>{busy?"Uploading…":"Add to library"}</button>
  </form>
  {assets.length===0?<p>No audio assets yet.</p>:assets.map(a=><article key={a.id}>
   <strong>{a.name}</strong><p className="source-meta">{(a.duration_ms/1000).toFixed(2)} s · {(a.size_bytes/1048576).toFixed(2)} MiB</p>
   <div className="id-line"><small>Music ID</small><code>{a.id}</code></div>
   <a href={url("api/music/"+a.id+"/original?download=1")}>Download original audio</a>
  </article>)}
 </section>
}
