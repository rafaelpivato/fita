import React,{useEffect,useState} from "react";

type Metadata={origin?:string;creator?:string;permissions?:string;source_url?:string;attribution?:string;permitted_uses?:string;mood?:string;bpm?:number;tags?:string[]};
export type MusicAsset={id:string;name:string;duration_ms:number;size_bytes:number;mime_type:string;catalog_key?:string|null;metadata?:Metadata};
type CatalogTrack={id:string;name:string;duration_ms:number;music_id:string|null;metadata:Metadata};
const url=(path:string)=>new URL(path,document.baseURI).href;
const moods=["rhythmic","upbeat","calm","suspenseful","neutral"];
function Provenance({meta}:{meta:Metadata}){
 return <details className="music-rights"><summary>Provenance &amp; usage</summary>
  <dl>
   {meta.creator&&<div><dt>Creator</dt><dd>{meta.creator}</dd></div>}
   {meta.origin&&<div><dt>Origin</dt><dd>{meta.origin==="bundled_generated"?"Original generated audio":meta.origin==="owner_upload"?"Owner upload":meta.origin}</dd></div>}
   <div><dt>Permission</dt><dd>{meta.permissions||"Owner confirmed permission; details not recorded."}</dd></div>
   {meta.permitted_uses&&<div><dt>Uses</dt><dd>{meta.permitted_uses}</dd></div>}
   {meta.attribution&&<div><dt>Attribution</dt><dd>{meta.attribution}</dd></div>}
   {meta.source_url&&<div><dt>Source</dt><dd><a href={meta.source_url} target="_blank" rel="noreferrer">Source reference</a></dd></div>}
  </dl>
 </details>
}
const matches=(a:{name:string;metadata?:Metadata},query:string,mood:string)=>
 (!mood||a.metadata?.mood===mood)&&query.trim().toLowerCase().split(/\s+/).every(word=>(a.name+" "+JSON.stringify(a.metadata||{})).toLowerCase().includes(word));
const summary=(a:{duration_ms:number;metadata?:Metadata})=>[(a.duration_ms/1000).toFixed(1)+" s",a.metadata?.mood,a.metadata?.bpm? a.metadata.bpm+" BPM":null,...(a.metadata?.tags||[])].filter(Boolean).join(" · ");

export function MusicLibrary({csrf,musicId}:{csrf:string;musicId?:string}){
 const [assets,setAssets]=useState<MusicAsset[]>([]);
 const [catalog,setCatalog]=useState<CatalogTrack[]>([]);
 const [tab,setTab]=useState<"catalog"|"library">(musicId?"library":"catalog");
 const [linked,setLinked]=useState(musicId);
 const [query,setQuery]=useState("");
 const [mood,setMood]=useState("");
 const [selected,setSelected]=useState<string|null>(null);
 const [approved,setApproved]=useState(false);
 const [file,setFile]=useState<File|null>(null);
 const [authorized,setAuthorized]=useState(false);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const [notice,setNotice]=useState("");
 async function refresh(){
  const [libraryResponse,catalogResponse]=await Promise.all([fetch(url("api/music"),{credentials:"same-origin"}),fetch(url("api/music/catalog"),{credentials:"same-origin"})]);
  if(!libraryResponse.ok||!catalogResponse.ok)throw new Error("Could not load the music library");
  const data=await libraryResponse.json() as {music:MusicAsset[]};
  const list=await catalogResponse.json() as {tracks:CatalogTrack[]};
  setAssets(data.music);setCatalog(list.tracks);
 }
 useEffect(()=>{void refresh().catch(e=>setError(e.message))},[csrf]);
 async function importTrack(id:string){
  if(!approved||selected!==id)return;setBusy(true);setError("");setNotice("");
  try{
   const response=await fetch(url("api/music/catalog/"+id+"/import"),{method:"POST",credentials:"same-origin",headers:{"X-CSRFToken":csrf,"Content-Type":"application/json"},body:JSON.stringify({authorized:true})});
   const result=await response.json().catch(()=>({error:"Unexpected response"}));
   if(!response.ok)throw new Error(result.error||"Import failed");
   setSelected(null);setApproved(false);await refresh();setNotice("Added to the reusable library. No project was changed.");
  }catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 async function upload(e:React.FormEvent<HTMLFormElement>){
  e.preventDefault();if(!file||!authorized)return;
  const form=e.currentTarget;setBusy(true);setError("");setNotice("");
  try{
   const data=new FormData(form), raw=Object.fromEntries(data.entries());
   const metadata:Metadata={};
   for(const key of ["creator","permissions","source_url","attribution","permitted_uses","mood"] as const)if(raw[key])metadata[key]=String(raw[key]);
   if(raw.bpm)metadata.bpm=Number(raw.bpm);
   if(raw.tags)metadata.tags=String(raw.tags).split(",").map(t=>t.trim()).filter(Boolean);
   data.set("file",file);data.set("authorized","true");data.set("metadata",JSON.stringify(metadata));
   const response=await fetch(url("api/music"),{method:"POST",credentials:"same-origin",headers:{"X-CSRFToken":csrf},body:data});
   const result=await response.json().catch(()=>({error:"Unexpected response"}));
   if(!response.ok)throw new Error(result.error||"Upload failed");
   setFile(null);setAuthorized(false);form.reset();await refresh();setNotice("Added to the local music library.");
  }catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 const shown=assets.filter(a=>(!linked||a.id===linked)&&matches(a,query,mood)), tracks=catalog.filter(a=>matches(a,query,mood));
 return <section className="panel music-library">
  <div className="job-head"><h2>Music library</h2><button className="quiet" disabled={busy} onClick={()=>void refresh().catch(e=>setError(e.message))}>Refresh</button></div>
  <p>Preview bundled tracks or upload authorized audio. Imported music is available across all projects.</p>
  {error&&<p role="alert" className="error">{error}</p>}
  {notice&&<p role="status">{notice}</p>}
  <div className="music-tabs">
   <button type="button" className={tab==="catalog"?"":"quiet"} aria-pressed={tab==="catalog"} onClick={()=>setTab("catalog")}>Starter catalog ({catalog.length})</button>
   <button type="button" className={tab==="library"?"":"quiet"} aria-pressed={tab==="library"} onClick={()=>{setTab("library");setLinked(undefined)}}>My library ({assets.length})</button>
  </div>
  <div className="music-filters"><label>Search<input value={query} onChange={e=>setQuery(e.target.value)} maxLength={200} placeholder="Name, mood, tags, creator"/></label><label>Mood<select value={mood} onChange={e=>setMood(e.target.value)}><option value="">Any mood</option>{moods.map(m=><option key={m} value={m}>{m}</option>)}</select></label></div>
  {tab==="catalog"?<>
   {tracks.length===0&&<p>No matching catalog tracks.</p>}
   {tracks.map(a=><article key={a.id}>
    <div className="job-head"><strong>{a.name}</strong>{a.music_id&&<span className="state">In library</span>}</div>
    <p className="source-meta">{summary(a)}</p>
    <audio controls preload="none" src={url("api/music/catalog/"+a.id+"/preview")}/>
    <Provenance meta={a.metadata}/>
    {a.music_id?<div className="id-line"><small>Music ID</small><code>{a.music_id}</code></div>:selected===a.id?<div className="music-approval">
      <label className="authorization"><input type="checkbox" checked={approved} onChange={e=>setApproved(e.target.checked)}/> I reviewed the provenance and have permission to use this track.</label>
      <div className="music-tabs"><button disabled={busy||!approved} onClick={()=>void importTrack(a.id)}>Add to library</button><button className="quiet" disabled={busy} onClick={()=>{setSelected(null);setApproved(false)}}>Cancel</button></div>
     </div>:<button className="quiet" disabled={busy} onClick={()=>{setSelected(a.id);setApproved(false)}}>Review &amp; import</button>}
   </article>)}
  </>:<>
   {linked&&<p>Showing the track from Activity. <a href="#/library" onClick={()=>setLinked(undefined)}>Show all tracks</a></p>}
   <details className="music-upload"><summary>Upload authorized audio</summary><form onSubmit={upload}>
    <label htmlFor="audioUpload">Audio file</label>
    <input type="file" id="audioUpload" accept="audio/*,.mp3,.wav,.m4a,.aac,.flac,.ogg,.opus,.mka" required disabled={busy} onChange={e=>setFile(e.target.files?.[0]||null)}/>
    <details><summary>Optional provenance &amp; tags</summary>
     <div className="music-fields">
      <label>Creator<input name="creator" maxLength={500}/></label><label>Mood<select name="mood"><option value="">Unspecified</option>{moods.map(m=><option key={m}>{m}</option>)}</select></label>
      <label>License / permission<input name="permissions" maxLength={1000}/></label><label>Source URL<input name="source_url" type="url" maxLength={500}/></label>
      <label>Attribution<input name="attribution" maxLength={500}/></label><label>Permitted uses<input name="permitted_uses" maxLength={1000}/></label>
      <label>BPM (if known)<input name="bpm" type="number" min={20} max={300}/></label><label>Tags (comma separated)<input name="tags" maxLength={500}/></label>
     </div>
    </details>
    <label className="authorization"><input type="checkbox" checked={authorized} required disabled={busy} onChange={e=>setAuthorized(e.target.checked)}/> I have permission to use this audio.</label>
    <button disabled={busy||!file||!authorized}>{busy?"Uploading…":"Add to library"}</button>
   </form></details>
   {shown.length===0?<p>No matching audio assets.</p>:shown.map(a=><article key={a.id}>
    <strong>{a.name}</strong><p className="source-meta">{summary(a)} · {(a.size_bytes/1048576).toFixed(2)} MiB</p>
    <audio controls preload="none" src={url("api/music/"+a.id+"/original")}/>
    <Provenance meta={a.metadata||{}}/>
    <div className="id-line"><small>Music ID</small><code>{a.id}</code></div>
    <a href={url("api/music/"+a.id+"/original?download=1")}>Download original audio</a>
   </article>)}
  </>}
 </section>
}
