import React,{useEffect,useState} from "react";
import {projectLink, reviewLink} from "./navigation";
import {MediaPlayer} from "./MediaPlayer";

const url=(path:string)=>new URL(path,document.baseURI).href;
async function api<T>(path:string,csrf:string,body?:object):Promise<T>{
 const r=await fetch(url(path),body===undefined?{credentials:"same-origin"}:{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json","X-CSRFToken":csrf},body:JSON.stringify(body)});
 const data=await r.json().catch(()=>({error:"Unexpected server response"}));
 if(!r.ok)throw new Error(data.error||"Request failed");
 return data as T;
}
type Profile=Record<string,number>;
type Storage=Record<string,number>;
type Job={id:string;kind:string;state:string;attempts:number;error:string;created_at:string;source_name:string|null;progress:number;stage:string;cancel_requested:boolean;artifacts_purged:boolean;project_id?:string;source_id?:string;music_id?:string;rendition?:{composition_id:string;composition_name:string;project_id:string;version:number;profile:{width:number;height:number;fps:number}}};
const kinds=["analysis","preview","export"];
const fields=["width","height","fps"];
const presets:Record<string,number[]>={"Low":[180,320,8],"SD":[480,854,15],"HD":[720,1280,24],"Full HD":[1080,1920,30]};
const bytes=(n:number)=>(n/1048576).toLocaleString(undefined,{maximumFractionDigits:1})+" MiB";

export function ProcessingSettings({csrf,processing}:{csrf:string;processing:Profile}){
 const [draft,setDraft]=useState<Profile>(processing);
 const [dirty,setDirty]=useState(false),[busy,setBusy]=useState(false),[message,setMessage]=useState(""),[error,setError]=useState("");
 const profileSignature=JSON.stringify(processing);
 useEffect(()=>{if(!dirty)setDraft(processing)},[profileSignature]);
 async function save(reset=false){setBusy(true);setError("");setMessage("");try{
   const answer=await api<{processing:Profile}>(reset?"api/settings/reset":"api/settings",csrf,reset?{}:draft);
   setDraft(answer.processing);setDirty(false);setMessage(reset?"Defaults restored.":"Saved for future jobs.");
 }catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 return <section className="panel"><h2>Processing profiles</h2><p>Changes apply to future jobs only. Lower resolution and frame rate reduce CPU and storage use.</p>
 <form onSubmit={e=>{e.preventDefault();void save()}}>
 {kinds.map(kind=><fieldset key={kind}><legend>{kind[0].toUpperCase()+kind.slice(1)}</legend>
 <div className="profile-preset">{Object.entries(presets).filter(([name])=>kind!=="analysis"||name!=="Full HD").map(([name,values])=><button key={name} className="quiet" type="button" disabled={busy} onClick={()=>{setDirty(true);setDraft(old=>({...old,...Object.fromEntries(fields.map((k,i)=>[kind+"_"+k,k==="fps"&&kind==="analysis"?Math.min(15,values[i]):values[i]]))}))}}>{name}</button>)}</div>
 <div className="profile-fields">{fields.map(key=><label key={key}>{key==="fps"?"FPS":key[0].toUpperCase()+key.slice(1)}<input type="number" required min={key==="fps"?1:64} max={key==="fps"?(kind==="analysis"?15:30):(kind==="analysis"?1280:1920)} step={key==="fps"?1:2} value={draft[kind+"_"+key]||""} disabled={busy} onChange={e=>{setDirty(true);setDraft(old=>({...old,[kind+"_"+key]:Number(e.target.value)}))}}/></label>)}</div>
 </fieldset>)}
 {error&&<p className="error" role="alert">{error}</p>}{message&&<p role="status">{message}</p>}
 <div className="button-row"><button disabled={busy||!dirty}>Save profiles</button><button type="button" className="quiet" disabled={busy} onClick={()=>void save(true)}>Restore defaults</button></div></form></section>
}
export function StoragePanel({csrf}:{csrf:string}){
 const [storage,setStorage]=useState<Storage|null>(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
 async function refresh(){setBusy(true);setError("");try{setStorage(await api<Storage>("api/storage",csrf))}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 useEffect(()=>{void refresh()},[csrf]);
 return <section className="panel"><h2>Storage</h2>{error&&<p className="error">{error}</p>}{storage&&<dl>{[
 ["Original videos",bytes(storage.source_bytes)+" · "+storage.source_originals],
 ["Reused references",String(storage.source_references)],
 ["Audio library",bytes(storage.music_bytes)],
 ["Generated artifacts",bytes(storage.artifact_bytes)],
 ["Model cache",bytes(storage.model_cache_bytes)],
 ["Disk free",bytes(storage.disk_free_bytes)+" / "+bytes(storage.disk_total_bytes)],
 ["Jobs eligible for cleanup",String(storage.purgeable_jobs)]
 ].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
 <p>Remove generated files in Activity. Originals, completed analysis and edit recipes are retained.</p><button className="quiet" disabled={busy} onClick={()=>void refresh()}>Refresh storage</button></section>
}
export function JobHistory({csrf}:{csrf:string}){
 const [rows,setRows]=useState<Job[]>([]),[offset,setOffset]=useState(0),[busy,setBusy]=useState(""),[error,setError]=useState("");
 const path="api/jobs?offset="+offset+"&limit=20";
 useEffect(()=>{let active=true;let pending=false;const poll=async()=>{if(pending)return;pending=true;try{const data=await api<{jobs:Job[]}>(path,csrf);if(active)setRows(data.jobs)}catch(e){if(active)setError((e as Error).message)}finally{pending=false}};void poll();const timer=window.setInterval(poll,3000);return()=>{active=false;clearInterval(timer)}},[path,csrf]);
 async function act(j:Job,action:string){if(action==="purge"&&!window.confirm("Remove generated files for this job? Original media and edit history will remain."))return;setBusy(j.id);setError("");try{await api("api/jobs/"+j.id+"/manage",csrf,{action,confirm:action==="purge"});setRows((await api<{jobs:Job[]}>(path,csrf)).jobs)}catch(e){setError((e as Error).message)}finally{setBusy("")}}
 return <section className="panel"><h2>Processing jobs</h2>{error&&<p className="error" role="alert">{error}</p>}{rows.length===0&&<p>No jobs on this page.</p>}{rows.map(j=>{
 const active=["running","queued"].includes(j.state),purge=!active&&!j.artifacts_purged&&!(j.kind==="source_analysis"&&j.state==="succeeded");
 const profile=j.rendition?.profile;
 const r=j.rendition;
 return <article key={j.id}><div className="job-head"><strong>{j.kind==="composition_preview"?"Composition preview":j.kind==="composition_export"?"Final export":j.kind==="source_analysis"?"Source analysis · "+(j.source_name||"Video"):j.music_id?"Music analysis":"Synthetic test"}</strong><span className="state">{j.cancel_requested&&active?"Cancelling":j.state}</span></div>
 {r?<p><a href={reviewLink(r.project_id,r.composition_id,r.version)}>{r.composition_name} · Review v{r.version} ›</a></p>:
   j.source_id&&j.project_id?<p><a href={projectLink(j.project_id)+"/originals/"+j.source_id}>Open original ›</a></p>:
   j.music_id?<p><a href={"#/library/"+j.music_id}>Open track ›</a></p>:null}
 <small>{new Date(j.created_at).toLocaleString()} · {j.attempts} attempt(s){profile&&" · "+profile.width+" × "+profile.height+" · "+profile.fps+" fps"}</small>
 {active&&<><p className="source-meta">{j.stage.replaceAll("_"," ")} · {j.progress}%</p><progress aria-label="Job progress" value={j.progress} max={100}/></>}
 {j.error&&<p className="error">{j.error}</p>}{j.artifacts_purged?<p>Generated files removed.</p>:j.kind==="synthetic_smoke"&&j.state==="succeeded"&&<MediaPlayer src={url("api/jobs/"+j.id+"/preview.mp4")}/>}
 <div className="button-row">{active&&!j.cancel_requested&&<button className="quiet" disabled={!!busy} onClick={()=>void act(j,"cancel")}>Cancel</button>}{["failed","cancelled"].includes(j.state)&&<button disabled={!!busy} onClick={()=>void act(j,"retry")}>Retry</button>}{purge&&<button className="quiet" disabled={!!busy} onClick={()=>void act(j,"purge")}>Clear generated files</button>}</div></article>
 })}<div className="button-row"><button className="quiet" disabled={!offset} onClick={()=>setOffset(Math.max(0,offset-20))}>Previous</button><small>Page {offset/20+1}</small><button className="quiet" disabled={rows.length<20} onClick={()=>setOffset(offset+20)}>Next</button></div></section>
}
