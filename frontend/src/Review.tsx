import {useEffect, useState} from "react";
import type {Composition, Detail} from "./Workspace";
import {Inspection, Edit, Rendition} from "./Inspection";
import {MediaPlayer} from "./MediaPlayer";
import {request, url, useResource} from "./api";
import {reviewLink} from "./navigation";
import type {MusicAsset} from "./MusicLibrary";

const pending=(job:Rendition)=>["queued","running"].includes(job.state);
const isExport=(r:Rendition)=>r.kind==="composition_export";
const label=(r:Rendition)=>isExport(r)?"Final MP4":"Preview";
const file=(r:Rendition)=>url("api/jobs/"+r.id+(isExport(r)?"/export.mp4":"/preview.mp4"));
const date=(s:string)=>new Date(s).toLocaleString(undefined,{dateStyle:"medium",timeStyle:"short"});

export function statusLabel(edit:Edit) {
  const running=edit.renditions.find(pending);
  const usable=edit.renditions.filter(r=>r.available);
  const latest=edit.renditions[0];
  if(running)return label(running)+" · "+running.state+" "+running.progress+"%";
  if(usable.some(isExport))return "MP4 ready";
  if(usable.length)return "Preview ready";
  if(!latest)return "Awaiting preview";
  if(latest.state==="succeeded")return "Files unavailable";
  return label(latest)+" "+latest.state;
}

type History={composition:Composition;versions:Edit[]};
type Props={csrf:string; detail:Detail; id:string; version:number};

export function Review({csrf,detail,id,version}:Props) {
  const history=useResource<History>("api/compositions/"+id+"/versions",5000);
  const music=useResource<{music:MusicAsset[]}>("api/music");
  const data=history.data;
  if(!data&&!history.error)return <p>Loading versions…</p>;
  const edit=data?.versions.find(v=>v.number===version);
  const latest=data?.versions[0];
  const link=(n:number)=>reviewLink(detail.project.id,id,n);
  if(data&&data.composition.project_id!==detail.project.id)
    return <p role="alert">This composition belongs to another project.</p>;
  return <>
    {history.error&&<p role="alert" className="error">{history.error} <button onClick={history.refresh}>Retry</button></p>}
    {data&&<>
      <div className="project-head">
        <h1>{data.composition.name}</h1>
        <label className="switch">Version history
          <select value={edit?.number??""} onChange={e=>location.hash=link(Number(e.target.value))}>
            {!edit&&<option value="" disabled>Choose a version</option>}
            {data.versions.map((v,i)=><option key={v.id} value={v.number}>
              v{v.number}{i===0?" · Latest":""} · {statusLabel(v)} · {date(v.created_at)}
            </option>)}
          </select>
        </label>
      </div>
      {!edit?<p role="alert">Version {version} was not found.</p>:<>
        {latest&&latest.number>edit.number&&<div className="update" role="status">
          Watching v{edit.number}. <a href={link(latest.number)}>Open newer version v{latest.number} ›</a>
        </div>}
        <Version key={edit.id} {...{csrf,detail,edit}} music={music.data?.music||[]} refresh={history.refresh}/>
        <section className="history">
          <h2>Version history</h2>
          {data.versions.map(v=><a key={v.id} className="history-row" aria-current={v.id===edit.id?"page":undefined} href={link(v.number)}>
            <strong>v{v.number} {v.id===edit.id?"· Open":""}</strong>
            <small>{date(v.created_at)} · {(v.duration_ms/1000).toFixed(1)} s</small>
            <span>{statusLabel(v)} ›</span>
          </a>)}
        </section>
      </>}
    </>}
  </>
}

type VersionProps={csrf:string;detail:Detail;edit:Edit;music:MusicAsset[];refresh:()=>void};
function Version({csrf,detail,edit,music,refresh}:VersionProps){
  const [position,setPosition]=useState(0);
  const [seek,setSeek]=useState<{ms:number}|null>(null);
  const [selected,setSelected]=useState("");
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const ready=edit.renditions.filter(job=>job.available);
  const preview=ready.find(job=>!isExport(job));
  const exported=ready.find(isExport);
  const current=ready.find(job=>job.id===selected)??preview??exported;
  const times=current?.clip_times;
  const visibleEdit=times?.length===edit.segments.length
      ? {...edit, segments:edit.segments.map((segment,i)=>({...segment,...times[i]}))}
      : edit;
  // A newly finished render must not interrupt a stream already under review.
  useEffect(()=>{setSelected(current?.id??"")},[current?.id]);
  const active=edit.renditions.filter(pending);
  async function render(mode:"preview"|"export"){
    setBusy(true);setError("");
    try {
      await request("api/edits/"+edit.id+"/"+mode,csrf,{});
      refresh();
    }catch(e){setError((e as Error).message)}finally{setBusy(false)}
  }
  function selectFile(id:string){setSeek(null);setSelected(id)}
  return <>
    <p className="subline">Version {edit.number} · {(edit.duration_ms/1000).toFixed(3)} s · {edit.segments.length} clips</p>
    <div className="review-grid">
      <section className="screen" aria-label="Watch version">
        {current?<div className="player">
          <MediaPlayer key={current.id} src={file(current)} review={{position,seek,onTime:setPosition}}/>
          <div className="file-switch">
            {ready.length===1?<strong>{label(current)} · {current.width} × {current.height}</strong>:
             <select aria-label="Playing file" value={current.id} onChange={e=>selectFile(e.target.value)}>
              {ready.map(r=><option key={r.id} value={r.id}>{label(r)} · {r.width} × {r.height} · {date(r.created_at)}</option>)}
             </select>}
            <a className="download" href={file(current)+"?download=1"}>Download {isExport(current)?"MP4":"preview"} ↓</a>
          </div>
        </div>:<div className="empty"><h2>{statusLabel(edit)}</h2>
          <p>Each version keeps its own preview and final MP4.</p></div>}
        {active.map(r=><div key={r.id} role="status">
          {label(r)} · {r.cancel_requested?"Cancelling":r.stage.replaceAll("_"," ")||r.state} · {r.progress}%
          <progress max={100} value={r.progress} aria-label={label(r)}/>
        </div>)}
        {["composition_preview","composition_export"].map(kind=>{
          const last=edit.renditions.find(r=>r.kind===kind);
          if(!last||pending(last)||last.available)return null;
          return <p key={kind} className="error">{label(last)} · {last.error||(last.state==="succeeded"?"File unavailable":last.state)}</p>
        })}
        {error&&<p className="error" role="alert">{error}</p>}
        <div className="button-row">
          {!preview&&!active.some(r=>!isExport(r))&&<button className="quiet" disabled={busy} onClick={()=>render("preview")}>Generate preview</button>}
          {exported?(current!==exported&&<a className="primary" href={file(exported)+"?download=1"}>Download final MP4 ↓</a>):
            !active.some(isExport)&&<button disabled={busy} onClick={()=>render("export")}>Export v{edit.number}</button>}
        </div>
        <details className="options">
          <summary>Files and rendering</summary>
          {edit.renditions.map(r=><div className="job-head" key={r.id}>
            <small>{label(r)} · {date(r.created_at)} · {r.width} × {r.height} · {r.fps} fps</small>
            {r.available?<button className="quiet" onClick={()=>selectFile(r.id)}>Watch</button>:<span>{r.artifacts_purged?"Removed":r.state==="succeeded"?"Missing":r.state}</span>}
          </div>)}
          <div className="button-row">
            {preview&&<button className="quiet" disabled={busy||active.some(r=>!isExport(r))} onClick={()=>render("preview")}>Render preview again</button>}
            {exported&&<button className="quiet" disabled={busy||active.some(isExport)} onClick={()=>render("export")}>Export again</button>}
            <a href="#/activity">Manage activity</a>
          </div>
        </details>
      </section>
      <div className="panel">
        <Inspection edit={visibleEdit} sources={detail.sources} music={music} playable={!!current} position={position}
          onSeek={ms=>{setSeek({ms});setPosition(ms)}}/>
        <details className="options">
          <summary>Request changes in ChatGPT</summary>
          <p>Describe your changes in the conversation. Use this reference to identify the cut.</p>
          <code>Fita · composition {edit.composition_id} · v{edit.number} · edit {edit.id}</code>
        </details>
      </div>
    </div>
  </>
}
