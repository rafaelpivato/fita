import React,{useEffect,useState} from "react";
import {MusicLibrary,MusicAsset} from "./MusicLibrary";
import {MediaPlayer} from "./MediaPlayer";

type Collection={id:string;name:string};
type Project={id:string;collection_id:string;name:string};
type Analysis={progress:number;stage:string;cancel_requested:boolean;id:string;number:number;state:string;job_id:string;error:string;transcript_count:number;language:string|null;transcription_status:string|null;silence_count:number;scene_count:number;intelligence?:{event_count:number;highlight_count:number;detectors:Record<string,{state:string}>}|null;frames:{index:number;timestamp_ms:number}[]};
type Source={reused:boolean;original_asset_id:string;id:string;name:string;duration_ms:number;width:number;height:number;size_bytes:number;sha256:string;has_audio:boolean;analysis:Analysis|null};
type RenditionJob={artifacts_purged:boolean;progress:number;stage:string;id:string;kind:string;state:string;error:string};
type Background={music_id:string;start_ms:number;end_ms:number;output_start_ms:number;output_end_ms?:number;gain_db:number;gain_keyframes?:{time_ms:number;gain_db:number}[];loop:boolean;fade_in_ms:number;fade_out_ms:number};
type Edit={audio?:{source_gain_db?:number;background?:Background;backgrounds?:Background[]};renditions:RenditionJob[];id:string;number:number;duration_ms:number;segments:{source_id:string;start_ms:number;end_ms:number;source_gain_db?:number}[]};
type Composition={id:string;name:string;latest_version:Edit|null};
type Detail={project:Project;sources:Source[];compositions:Composition[]};

const url=(path:string)=>new URL(path,document.baseURI).href;
async function request<T>(path:string,csrf:string,body?:object|FormData):Promise<T>{
 const form=body instanceof FormData;
 const res=await fetch(url(path),body===undefined?{credentials:"same-origin"}:{
   method:"POST",credentials:"same-origin",
   headers:form?{"X-CSRFToken":csrf}:{"Content-Type":"application/json","X-CSRFToken":csrf},
   body:form?body:JSON.stringify(body)
 });
 const data=await res.json().catch(()=>({error:"Unexpected server response"}));
 if(!res.ok)throw new Error(data.error||"Request failed");
 return data as T;
}
const duration=(ms:number)=>(ms/1000).toFixed(3)+" s";
export function Workspace({csrf}:{csrf:string}){
 const [collections,setCollections]=useState<Collection[]>([]);
 const [projects,setProjects]=useState<Project[]>([]);
 const [collectionId,setCollectionId]=useState("");
 const [projectId,setProjectId]=useState("");
 const [detail,setDetail]=useState<Detail|null>(null);
 const [music,setMusic]=useState<MusicAsset[]>([]);
 const [collectionName,setCollectionName]=useState("");
 const [projectName,setProjectName]=useState("");
 const [file,setFile]=useState<File|null>(null);
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const [notice,setNotice]=useState("");
 const [rename,setRename]=useState(""),[destination,setDestination]=useState("");
 const [renameCollection,setRenameCollection]=useState("");
 const [fromId,setFromId]=useState(""),[available,setAvailable]=useState<Source[]>([]),[reuseId,setReuseId]=useState("");
 useEffect(()=>{setRename(projects.find(p=>p.id===projectId)?.name||"");setDestination(projects.find(p=>p.id===projectId)?.collection_id||"");setFromId("");setReuseId("");setAvailable([])},[projectId]);
 useEffect(()=>{let active=true;setAvailable([]);setReuseId("");if(fromId)void request<Detail>("api/projects/"+fromId,csrf).then(d=>{if(active)setAvailable(d.sources)}).catch(e=>{if(active)setError(e.message)});return()=>{active=false}},[fromId,csrf]);

 async function reload(){
   const [c,p]=await Promise.all([request<{collections:Collection[]}>("api/collections",csrf),request<{projects:Project[]}>("api/projects",csrf)]);
   setCollections(c.collections);setProjects(p.projects);
   setCollectionId(old=>old||c.collections[0]?.id||"");
   setProjectId(old=>old||p.projects[0]?.id||"");
 }
 useEffect(()=>{void reload().catch(e=>setError(e.message))},[csrf]);
 useEffect(()=>{
   if(!projectId){setDetail(null);return;}
   let active=true;setDetail(null);
   const poll=()=>request<Detail>("api/projects/"+projectId,csrf).then(x=>{if(active)setDetail(x)}).catch(e=>{if(active)setError(e.message)});
   void poll();const timer=window.setInterval(poll,4000);
   return()=>{active=false;window.clearInterval(timer)};
 },[projectId,csrf]);
 async function action(fn:()=>Promise<void>){setBusy(true);setError("");setNotice("");try{await fn()}catch(e){setError((e as Error).message)}finally{setBusy(false)}}
 async function addCollection(e:React.FormEvent){e.preventDefault();await action(async()=>{
   const c=await request<Collection>("api/collections",csrf,{name:collectionName});setCollectionName("");await reload();setCollectionId(c.id);
 })}
 async function addProject(e:React.FormEvent){e.preventDefault();await action(async()=>{
   const p=await request<Project>("api/projects",csrf,{collection_id:collectionId,name:projectName});setProjectName("");await reload();setProjectId(p.id);
 })}
 async function upload(e:React.FormEvent<HTMLFormElement>){e.preventDefault();if(!file||!projectId)return;const formElement=e.currentTarget;await action(async()=>{
   const data=new FormData();data.append("file",file);
   const item=await request<Source>("api/projects/"+projectId+"/sources",csrf,data);
   setFile(null);formElement.reset();setDetail(await request<Detail>("api/projects/"+projectId,csrf));
   setNotice("Imported "+item.name+"; original preserved. Analysis queued.");
 })}
 return <><MusicLibrary csrf={csrf} onChange={setMusic}/><section className="workspace panel">
   <h2>Media workspace</h2>
   {error&&<p role="alert" className="error">{error}</p>}
   {notice&&<p role="status">{notice}</p>}
   <div className="workspace-controls">
    <form onSubmit={addCollection}><label htmlFor="collectionName">New collection</label><input id="collectionName" value={collectionName} onChange={e=>setCollectionName(e.target.value)} maxLength={120} required/><button disabled={busy}>Create collection</button></form>
    <form onSubmit={addProject}><label htmlFor="collectionSelect">Collection</label><select id="collectionSelect" value={collectionId} onChange={e=>setCollectionId(e.target.value)} required><option value="">Select collection</option>{collections.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select><label htmlFor="projectName">New project</label><input id="projectName" value={projectName} onChange={e=>setProjectName(e.target.value)} maxLength={120} required/><button disabled={busy||!collectionId}>Create project</button></form>
   </div>
   <div className="project-selector"><label htmlFor="projectSelect">Active project</label><select id="projectSelect" value={projectId} disabled={busy} onChange={e=>{setProjectId(e.target.value);setFile(null)}}><option value="">Select project</option>{projects.map(p=><option key={p.id} value={p.id}>{p.name} · {collections.find(c=>c.id===p.collection_id)?.name||"Collection"}</option>)}</select><button className="quiet" disabled={busy} onClick={()=>void action(reload)}>Refresh</button></div>
   {detail&&<>
     <div className="id-line"><small>Project ID</small><code>{detail.project.id}</code></div>
     <details className="management"><summary>Organize project and reuse media</summary>
     <form onSubmit={e=>{e.preventDefault();void action(async()=>{await request("api/projects/"+projectId+"/update",csrf,{name:rename,collection_id:destination});await reload();setDetail(await request<Detail>("api/projects/"+projectId,csrf));setNotice("Project updated.")})}}>
     <label>Project name<input value={rename} onChange={e=>setRename(e.target.value)} required maxLength={120}/></label>
     <label>Move to collection<select value={destination} onChange={e=>setDestination(e.target.value)} required><option value="">Select collection</option>{collections.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
     <button disabled={busy||!destination}>Save project</button></form>
     <form onSubmit={e=>{e.preventDefault();void action(async()=>{await request("api/collections/"+detail.project.collection_id+"/update",csrf,{name:renameCollection});await reload();setRenameCollection("");setNotice("Collection renamed.")})}}>
     <label>Rename current collection<input placeholder={collections.find(c=>c.id===detail.project.collection_id)?.name} value={renameCollection} onChange={e=>setRenameCollection(e.target.value)} required maxLength={120}/></label><button disabled={busy}>Rename collection</button></form>
     <form onSubmit={e=>{e.preventDefault();void action(async()=>{await request("api/projects/"+projectId+"/reuse",csrf,{source_id:reuseId});setDetail(await request<Detail>("api/projects/"+projectId,csrf));setNotice("Video linked without copying the original.")})}}>
     <label>Reuse a video from<select value={fromId} onChange={e=>setFromId(e.target.value)}><option value="">Select another project</option>{projects.filter(p=>p.id!==projectId).map(p=><option key={p.id} value={p.id}>{p.name} · {collections.find(c=>c.id===p.collection_id)?.name}</option>)}</select></label>
     <label>Source video<select value={reuseId} onChange={e=>setReuseId(e.target.value)} required><option value="">Select a video</option>{available.map(s=><option key={s.id} value={s.id}>{s.name} · {duration(s.duration_ms)}</option>)}</select></label>
     <button disabled={busy||!reuseId}>Reuse original</button></form></details>
     <form onSubmit={upload} className="upload"><label htmlFor="videoUpload">Upload an original video to {detail.project.name}</label><input id="videoUpload" type="file" accept="video/*,.mp4,.mov,.mkv,.webm" onChange={e=>setFile(e.target.files?.[0]||null)} disabled={busy} required/><button disabled={busy||!file}>{busy?"Working…":"Import video"}</button></form>
     <h3>Source videos</h3>
     {detail.sources.length===0?<p>No videos yet.</p>:detail.sources.map(s=><article key={s.id}><strong>{s.name}</strong>{s.reused&&<p className="source-meta">Reused original · no duplicate video file</p>}<p className="source-meta">{duration(s.duration_ms)} · {s.width} × {s.height} · {(s.size_bytes/1048576).toFixed(2)} MiB · {s.has_audio?"Audio":"Silent"}</p><div className="id-line"><small>Source ID</small><code>{s.id}</code></div><a href={url("api/sources/"+s.id+"/original?download=1")}>Download original</a>
      <p className="source-meta" role="status">Analysis: <strong>{s.analysis?.state||"Waiting to queue"}</strong>{s.analysis&&" · v"+s.analysis.number}</p>
      {s.analysis&&["queued","running"].includes(s.analysis.state)&&<><small>{s.analysis.stage.replaceAll("_"," ")} · {s.analysis.progress}%</small><progress aria-label="Analysis progress" value={s.analysis.progress} max={100}/></>}
      {s.analysis?.error&&<p role="alert" className="error">{s.analysis.error}</p>}
      {s.analysis?.state==="succeeded"&&<><p className="source-meta">{s.analysis.transcription_status==="no_speech"?"No speech detected":s.analysis.transcription_status==="no_audio"?"No audio track":s.analysis.transcription_status==="silent_audio"?"Silent audio":s.analysis.transcript_count+" transcript segments"+(s.analysis.language?" ("+s.analysis.language+")":"")} · {s.analysis.silence_count} silences · {s.analysis.scene_count} scene changes · {s.analysis.frames.length} frames</p>{s.analysis.intelligence?<p className="source-meta">{s.analysis.intelligence.highlight_count} highlight candidates · {s.analysis.intelligence.event_count} local signals{Object.values(s.analysis.intelligence.detectors).some(d=>d.state==="unavailable"||d.state==="failed")?" · Some detectors unavailable":""}</p>:<p className="source-meta">Reanalyze for local highlight detection.</p>}<MediaPlayer src={url("api/jobs/"+s.analysis.job_id+"/preview.mp4")} label="Play source preview"/></>}
     </article>)}
     <h3>Compositions</h3>
     <p>Review the latest edit preview here. Revise with ChatGPT or export the exact version when ready.</p>
     {detail.compositions.map(c=><article key={c.id}><strong>{c.name}</strong>{c.latest_version&&<><p className="source-meta">Version {c.latest_version.number} · {c.latest_version.segments.length} segments · {duration(c.latest_version.duration_ms)}</p><div className="id-line"><small>Edit ID</small><code>{c.latest_version.id}</code></div>
       <p className="source-meta">Default source audio gain: {c.latest_version.audio?.source_gain_db??0} dB{c.latest_version.segments.some(s=>s.source_gain_db!==undefined)&&" · "+c.latest_version.segments.filter(s=>s.source_gain_db!==undefined).length+" segment overrides"}</p>
       {(c.latest_version.audio?.backgrounds??(c.latest_version.audio?.background?[c.latest_version.audio.background]:[])).map((track,i)=><p key={i} className="source-meta">Background {i+1}: {music.find(a=>a.id===track.music_id)?.name||track.music_id} · {track.gain_keyframes?.length?"Variable gain ("+track.gain_keyframes.length+" keyframes)":track.gain_db+" dB"} · {track.loop?"Loop":"Single clip"} · {duration(track.output_start_ms)} – {track.output_end_ms===undefined?"End":duration(track.output_end_ms)} · fades {track.fade_in_ms}/{track.fade_out_ms} ms</p>)}
       {!c.latest_version.audio?.background&&!c.latest_version.audio?.backgrounds?.length&&<p className="source-meta">No background track</p>}
       {c.latest_version.renditions.map(r=><div key={r.id}><p className="source-meta">{r.kind==="composition_export"?"Export":"Preview"} · {r.state}</p>{r.error&&<p className="error">{r.error}</p>}{r.artifacts_purged?<p>Generated files removed.</p>:r.state==="succeeded"&&<><MediaPlayer src={url("api/jobs/"+r.id+(r.kind==="composition_export"?"/export.mp4":"/preview.mp4"))} label={r.kind==="composition_export"?"Play final export":"Play preview"}/></>}</div>)}
       <div className="button-row"><button className="quiet" disabled={busy||c.latest_version.renditions.some(r=>r.kind==="composition_preview"&&["queued","running"].includes(r.state))} onClick={()=>void action(async()=>{await request("api/edits/"+c.latest_version!.id+"/preview",csrf,{});setDetail(await request<Detail>("api/projects/"+projectId,csrf));setNotice("Preview queued.");})}>Preview version {c.latest_version.number}</button>
       <button disabled={busy||c.latest_version.renditions.some(r=>r.kind==="composition_export"&&["queued","running"].includes(r.state))} onClick={()=>void action(async()=>{await request("api/edits/"+c.latest_version!.id+"/export",csrf,{});setDetail(await request<Detail>("api/projects/"+projectId,csrf));setNotice("Export queued.");})}>Export version {c.latest_version.number}</button></div></>}</article>)}
   </>}
 </section></>
}
