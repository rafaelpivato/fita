import React, {useEffect, useState} from "react";
import {MediaPlayer} from "./MediaPlayer";
import {request, url, useResource} from "./api";
import {projectLink, reviewLink, Route} from "./navigation";
import {Review, statusLabel} from "./Review";
import type {Edit} from "./Inspection";

type Collection={id:string;name:string};
type Language="auto"|"pt"|"en";
const languageLabels:Record<Language,string>={auto:"Automatic detection",pt:"Portuguese (Brazil)",en:"English"};
type Project={id:string;collection_id:string;name:string;transcription_language:Language};
type Analysis={progress:number;stage:string;cancel_requested:boolean;id:string;number:number;state:string;job_id:string;error:string;transcript_count:number;language:string|null;language_requested:Language;language_origin:"project"|"source";transcription_status:string|null;silence_count:number;scene_count:number;intelligence?:{event_count:number;highlight_count:number;detectors:Record<string,{state:string}>}|null;frames:{index:number;timestamp_ms:number}[]};
export type Source={reused:boolean;original_asset_id:string;id:string;name:string;duration_ms:number;width:number;height:number;size_bytes:number;sha256:string;has_audio:boolean;analysis:Analysis|null};
export type Composition={id:string;name:string;project_id:string;latest_version:Edit|null};
export type Detail={project:Project;sources:Source[];compositions:Composition[]};
type ProjectRoute=Extract<Route,{area:"projects"}>;
const duration=(ms:number)=>(ms/1000).toFixed(1)+" s";

function readLast(key:string) {
  try {return localStorage.getItem(key)} catch {return null}
}

export function Workspace({csrf,route,username}:{csrf:string;route:ProjectRoute;username:string}){
 const key="fita.lastProject."+username;
 const list=useResource<{projects:Project[]}>("api/projects");
 const groups=useResource<{collections:Collection[]}>("api/collections");
 const projects=list.data?.projects||[], collections=groups.data?.collections||[];
 const projectId=route.project||projects.find(p=>p.id===readLast(key))?.id||projects[0]?.id||"";
 const project=useResource<Detail>(projectId?"api/projects/"+projectId:"",route.composition||route.organize?0:8000);
 const [collectionName,setCollectionName]=useState("");
 const [projectName,setProjectName]=useState("");
 const [newLanguage,setNewLanguage]=useState<Language>("auto");
 const [group,setGroup]=useState("");
 const [busy,setBusy]=useState(false);
 const [error,setError]=useState("");
 const collectionId=group||collections[0]?.id||"";
 const detail=project.data;
 useEffect(()=>{
   if(detail)try{localStorage.setItem(key,detail.project.id)}catch{/* Optional device preference. */}
 },[key,detail?.project.id]);
 function reload(){list.refresh();groups.refresh();project.refresh()}
 async function create(e:React.FormEvent,kind:"projects"|"collections"){
   e.preventDefault();setBusy(true);setError("");
   try{
     const row=await request<{id:string}>("api/"+kind,csrf,kind==="projects"?{name:projectName,collection_id:collectionId,transcription_language:newLanguage}:{name:collectionName});
     if(kind==="collections"){setCollectionName("");setGroup(row.id)}
     else {setProjectName("");setNewLanguage("auto");location.hash=projectLink(row.id)+"/originals"}
     reload();
   }catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 const loadError=list.error||groups.error||project.error;
 if(route.composition&&route.version&&projectId) return <>
   <a className="back" href={projectLink(projectId)}>‹ {detail?.project.name||"Back to project"}</a>
   {project.error&&<p role="alert" className="error">{project.error} <button onClick={project.refresh}>Retry</button></p>}
   {detail&&<Review key={route.composition} csrf={csrf} detail={detail} id={route.composition} version={route.version}/>}
   {!detail&&!project.error&&<p>Opening project…</p>}
 </>;
 return <>
   {loadError&&<p className="error" role="alert">{loadError} <button onClick={reload}>Retry</button> <a href="#/projects">My projects</a></p>}
   {!list.data&&!loadError&&<p>Loading projects…</p>}
   {list.data&&<>
    <div className="project-head">
      <div><div className="eyebrow">{collections.find(c=>c.id===detail?.project.collection_id)?.name||"Projects"}</div>
      <h1>{detail?.project.name||projects.find(p=>p.id===projectId)?.name||"Your projects"}</h1></div>
      {projects.length>0&&<label className="switch">Switch project
        <select value={projectId} onChange={e=>location.hash=projectLink(e.target.value)}>
          {projects.map(p=><option key={p.id} value={p.id}>{p.name} · {collections.find(c=>c.id===p.collection_id)?.name}</option>)}
        </select>
      </label>}
    </div>
    {detail&&<div className="tabs">
      <a href={projectLink(projectId)} aria-current={!route.originals&&!route.organize?"page":undefined}>Compositions <small>{detail.compositions.length}</small></a>
      <a href={projectLink(projectId)+"/originals"} aria-current={route.originals?"page":undefined}>Originals <small>{detail.sources.length}</small></a>
      <a href={projectLink(projectId)+"/organize"} aria-current={route.organize?"page":undefined}>Manage</a>
    </div>}
    {detail&&<ProjectBody key={projectId} {...{route,detail,csrf,collections,projects,reload}}/>}
    {(route.organize||!projectId)&&<section className="panel">
      <h2>New project or collection</h2>
      {error&&<p className="error" role="alert">{error}</p>}
      <div className="layout">
        <form onSubmit={e=>void create(e,"collections")}>
          <label htmlFor="collectionName">New collection</label><input id="collectionName" value={collectionName} onChange={e=>setCollectionName(e.target.value)} maxLength={120} required/>
          <button disabled={busy}>Create collection</button>
        </form>
        <form onSubmit={e=>void create(e,"projects")}>
          <label htmlFor="collectionSelect">Collection</label><select id="collectionSelect" value={collectionId} onChange={e=>setGroup(e.target.value)} required><option value="">Select collection</option>{collections.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select>
          <label htmlFor="projectName">New project</label><input id="projectName" value={projectName} onChange={e=>setProjectName(e.target.value)} maxLength={120} required/>
          <label htmlFor="newProjectLanguage">Transcription language for new project</label>
          <select id="newProjectLanguage" value={newLanguage} onChange={e=>setNewLanguage(e.target.value as Language)}>{Object.entries(languageLabels).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select>
          <button disabled={busy||!collectionId}>Create project</button>
        </form>
      </div>
    </section>}
   </>}
 </>
}

function Cover({source}:{source?:Source}){
 const [failed,setFailed]=useState(false);
 return <span className="cover">
    {source?.analysis?.frames.length&&!failed?<img loading="lazy" alt="" src={url("api/sources/"+source.id+"/thumbnail")} onError={()=>setFailed(true)}/>:null}
    <svg width="34" height="34" viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="16" fill="#0e1519" opacity=".8"/><path fill="white" d="M13 10v12l9-6z"/></svg>
 </span>
}

function Compositions({detail}:{detail:Detail}) {
 const sorted=[...detail.compositions].sort((a,b)=>(b.latest_version?.created_at||"").localeCompare(a.latest_version?.created_at||""));
 return <>
   <div className="section-head"><h2>Recent edits</h2>
     <small>Ask ChatGPT to create or revise a composition.</small>
   </div>
   {!sorted.length&&<section className="panel"><h2>No compositions yet</h2>
    {detail.sources.length?<p>Ask ChatGPT to edit the original videos in “{detail.project.name}” using Fita.</p>:<a href={projectLink(detail.project.id)+"/originals"}>Import your first video</a>}</section>}
   <div className="cards">{sorted.map(c=>{
     const edit=c.latest_version;
     if(!edit)return <div key={c.id} className="panel">{c.name} · No versions yet</div>;
     const first=detail.sources.find(s=>s.id===edit.segments[0]?.source_id);
     return <a className="card" key={c.id} href={reviewLink(detail.project.id,c.id,edit.number)}>
       <Cover key={first?.id} source={first}/>
       <span className="summary"><strong>{c.name}</strong>
        <small>v{edit.number} · {duration(edit.duration_ms)} · {edit.segments.length} clips</small>
        <span className="outcome">{statusLabel(edit)}</span>
       </span>
       <span aria-hidden="true" className="chevron">›</span>
     </a>
   })}</div>
 </>
}

function ProjectBody({detail,route,csrf,collections,projects,reload}:{
 detail:Detail;route:ProjectRoute;csrf:string;collections:Collection[];projects:Project[];reload:()=>void
}){
 const projectId=detail.project.id;
 const [file,setFile]=useState<File|null>(null);
 const [busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
 const [rename,setRename]=useState(detail.project.name),[destination,setDestination]=useState(detail.project.collection_id);
 const [renameCollection,setRenameCollection]=useState("");
 const [projectLanguage,setProjectLanguage]=useState<Language>(detail.project.transcription_language||"auto");
 useEffect(()=>{setProjectLanguage(detail.project.transcription_language||"auto")},[detail.project.transcription_language]);
 const [fromId,setFromId]=useState(""),[reuseId,setReuseId]=useState("");
 const other=useResource<Detail>(fromId?"api/projects/"+fromId:"");
 const available=other.data?.sources||[];
 async function action(fn:()=>Promise<void>){
   setBusy(true);setError("");setNotice("");
   try{await fn();reload()}catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 const sources=route.source?detail.sources.filter(s=>s.id===route.source):detail.sources;
 if(!route.organize&&!route.originals)return <Compositions detail={detail}/>;
 return <section className="panel workspace">
   {(error||other.error)&&<p className="error" role="alert">{error||other.error}</p>}
   {notice&&<p role="status">{notice}</p>}
   {route.organize?<><h2>Manage project</h2>
     <div className="id-line"><small>Project ID</small><code>{detail.project.id}</code></div>
     <details className="management" open><summary>Project settings, collection and media</summary>
     <form onSubmit={e=>{e.preventDefault();void action(async()=>{await request("api/projects/"+projectId+"/update",csrf,{name:rename,collection_id:destination});setNotice("Project updated.")})}}>
     <label>Project name<input value={rename} onChange={e=>setRename(e.target.value)} required maxLength={120}/></label>
     <label>Move to collection<select value={destination} onChange={e=>setDestination(e.target.value)} required><option value="">Select collection</option>{collections.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
     <button disabled={busy||!destination}>Save project</button></form>
     <form onSubmit={e=>{e.preventDefault();void action(async()=>{await request("api/projects/"+projectId+"/update",csrf,{transcription_language:projectLanguage});setNotice("Project language saved.")})}}>
     <label>Project transcription language<select value={projectLanguage} onChange={e=>setProjectLanguage(e.target.value as Language)}>{Object.entries(languageLabels).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label>
     <small>Applies to new analyses that follow the project setting. Existing results and video-specific overrides stay unchanged.</small>
     <button disabled={busy||projectLanguage===(detail.project.transcription_language||"auto")}>Save language</button></form>
     <form onSubmit={e=>{e.preventDefault();void action(async()=>{await request("api/collections/"+detail.project.collection_id+"/update",csrf,{name:renameCollection});setRenameCollection("");setNotice("Collection renamed.")})}}>
     <label>Rename current collection<input placeholder={collections.find(c=>c.id===detail.project.collection_id)?.name} value={renameCollection} onChange={e=>setRenameCollection(e.target.value)} required maxLength={120}/></label><button disabled={busy}>Rename collection</button></form>
     <form onSubmit={e=>{e.preventDefault();void action(async()=>{await request("api/projects/"+projectId+"/reuse",csrf,{source_id:reuseId});setNotice("Video linked without copying the original.")})}}>
     <label>Reuse a video from<select value={fromId} onChange={e=>{setFromId(e.target.value);setReuseId("")}}><option value="">Select another project</option>{projects.filter(p=>p.id!==projectId).map(p=><option key={p.id} value={p.id}>{p.name} · {collections.find(c=>c.id===p.collection_id)?.name}</option>)}</select></label>
     <label>Source video<select value={reuseId} onChange={e=>setReuseId(e.target.value)} required><option value="">Select a video</option>{available.map(s=><option key={s.id} value={s.id}>{s.name} · {duration(s.duration_ms)}</option>)}</select></label>
     <button disabled={busy||!reuseId}>Reuse original</button></form></details>

   </>:<>
   {route.source?<a className="back" href={projectLink(projectId)+"/originals"}>‹ All originals</a>:
    <form className="upload" onSubmit={e=>{
      e.preventDefault();
      if(!file)return;
      const form=e.currentTarget, body=new FormData();
      body.append("file",file);
      void action(async()=>{
        const item=await request<Source>("api/projects/"+projectId+"/sources",csrf,body);
        setFile(null);form.reset();setNotice("Imported "+item.name+". Analysis queued.");
      })
    }}>
      <label htmlFor="videoUpload">Import original video</label>
      <small>Transcription: {languageLabels[detail.project.transcription_language||"auto"]} · <a href={projectLink(projectId)+"/organize"}>Change project language</a></small>
      <input id="videoUpload" type="file" accept="video/*,.mp4,.mov,.mkv,.webm" onChange={e=>setFile(e.target.files?.[0]||null)} disabled={busy} required/>
      <button disabled={busy||!file}>{busy?"Importing…":"Import video"}</button>
    </form>}
    {sources.length===0?<p>{route.source?"Source not found.":"No videos yet."}</p>:sources.map(s=><article key={s.id}>
      <div className="source-heading"><Cover source={s}/><strong>{s.name}</strong></div>
{s.reused&&<p className="source-meta">Reused original · no duplicate video file</p>}<p className="source-meta">{duration(s.duration_ms)} · {s.width} × {s.height} · {(s.size_bytes/1048576).toFixed(2)} MiB · {s.has_audio?"Audio":"Silent"}</p><details><summary>Source ID</summary><code>{s.id}</code></details><a href={url("api/sources/"+s.id+"/original?download=1")}>Download original</a>
      <p className="source-meta" role="status">Analysis: <strong>{s.analysis?.state||"Waiting to queue"}</strong>{s.analysis&&" · v"+s.analysis.number}</p>
      {s.analysis&&["queued","running"].includes(s.analysis.state)&&<><small>{s.analysis.stage.replaceAll("_"," ")} · {s.analysis.progress}%</small><progress aria-label="Analysis progress" value={s.analysis.progress} max={100}/></>}
      {s.analysis&&<p className="source-meta">Transcription setting: {languageLabels[s.analysis.language_requested||"auto"]} · {s.analysis.language_origin==="source"?"Video override":"Project default at analysis time"}</p>}
      {s.analysis?.error&&<p role="alert" className="error">{s.analysis.error}</p>}
      {s.analysis?.state==="succeeded"&&<><p className="source-meta">{s.analysis.transcription_status==="no_speech"?"No speech detected":s.analysis.transcription_status==="no_audio"?"No audio track":s.analysis.transcription_status==="silent_audio"?"Silent audio":s.analysis.transcript_count+" transcript segments"+(s.analysis.language?" ("+s.analysis.language+")":"")} · {s.analysis.silence_count} silences · {s.analysis.scene_count} scene changes · {s.analysis.frames.length} frames</p>{s.analysis.intelligence?<p className="source-meta">{s.analysis.intelligence.highlight_count} highlight candidates · {s.analysis.intelligence.event_count} local signals{Object.values(s.analysis.intelligence.detectors).some(d=>d.state==="unavailable"||d.state==="failed")?" · Some detectors unavailable":""}</p>:<p className="source-meta">Reanalyze for local highlight detection.</p>}<MediaPlayer src={url("api/jobs/"+s.analysis.job_id+"/preview.mp4")} label="Play source preview"/></>}
     </article>)}
   </>}
 </section>
}
