import React, {useEffect,useState} from "react";
import {createRoot} from "react-dom/client";
import "./style.css";
import {MediaPlayer,PlaybackProvider} from "./MediaPlayer";
import {Workspace} from "./Workspace";

type Session = { initialized:boolean; authenticated:boolean; username:string|null; csrf:string };
type Job = {id:string;kind:string;state:string;attempts:number;error:string;created_at:string;source_name:string|null};
type Status = {milestone:string;processing:Record<string,number>;jobs:Job[]};
const url=(path:string)=>new URL(path,document.baseURI).href;
async function api<T>(path:string, csrf?:string, body?:object):Promise<T>{
  const r=await fetch(url(path),body===undefined?{credentials:"same-origin"}:{
    method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json","X-CSRFToken":csrf||""},
    body:JSON.stringify(body)
  });
  const data=await r.json();
  if(!r.ok) throw new Error(data.error||"Request failed");
  return data as T;
}
function App(){
 const [session,setSession]=useState<Session|null>(null);
 const [status,setStatus]=useState<Status|null>(null);
 const [username,setUsername]=useState("");
 const [password,setPassword]=useState("");
 const [confirmation,setConfirmation]=useState("");
 const [error,setError]=useState("");
 const [busy,setBusy]=useState(false);
 const refresh=()=>api<Session>("api/session").then(setSession).catch(e=>setError(e.message));
 useEffect(()=>{void refresh()},[]);
 useEffect(()=>{
  if(!session?.authenticated){setStatus(null);return;}
  let active=true;
  const poll=()=>api<Status>("api/status").then(d=>{if(active)setStatus(d)}).catch(e=>{if(active)setError(e.message)});
  void poll();const timer=window.setInterval(poll,2000);
  return ()=>{active=false;clearInterval(timer)};
 },[session?.authenticated]);
 async function submit(e:React.FormEvent){
  e.preventDefault();if(!session)return;
  setBusy(true);setError("");
  try{await api(session.initialized?"api/login":"api/setup",session.csrf,{username,password,password_confirmation:confirmation});setPassword("");setConfirmation("");await refresh()}catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 async function queue(){
  if(!session)return;setBusy(true);setError("");
  try{await api("api/jobs",session.csrf,{});setStatus(await api<Status>("api/status"))}catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 async function logout(){
  if(!session)return;setError("");
  try{await api("api/logout",session.csrf,{});await refresh()}catch(e){setError((e as Error).message)}
 }
 return <main>
  <header><div className="brand"><span className="mark" aria-hidden="true">◧</span> fita<span className="dot">.</span></div>{session?.authenticated&&<button className="quiet" onClick={logout}>Sign out</button>}</header>
  {error&&<p role="alert" className="error">{error}</p>}
  {!session?<p>Connecting to Fita…</p>:!session.authenticated?<section className="login">
    <div className="eyebrow">Private workspace</div><h1>{session.initialized?"Welcome back.":"Set up Fita."}</h1>
    <p>{session.initialized?"Unlock your audiovisual workspace.":"Create the first administrator account. Use the same account to authorize ChatGPT."}</p>
    <form onSubmit={submit}><label htmlFor="username">Username</label><input id="username" autoComplete="username" maxLength={150} value={username} onChange={e=>setUsername(e.target.value)} required/><label htmlFor="password">Password</label><input id="password" type="password" autoComplete={session.initialized?"current-password":"new-password"} minLength={session.initialized?1:12} maxLength={256} value={password} onChange={e=>setPassword(e.target.value)} required/>
    {!session.initialized&&<><label htmlFor="confirmation">Confirm password</label><input id="confirmation" type="password" autoComplete="new-password" minLength={12} maxLength={256} value={confirmation} onChange={e=>setConfirmation(e.target.value)} required/></>}
    <button disabled={busy}>{busy?"Please wait…":session.initialized?"Unlock":"Create workspace"}</button></form>
  </section>:<PlaybackProvider>
    <section className="hero"><div className="eyebrow">M4 · Audio & music</div><h1>Studio overview</h1><p>Import videos and authorized audio, prepare source analysis and render compositions through ChatGPT.</p><button disabled={busy} onClick={queue}>Run synthetic smoke test</button></section>
    <Workspace csrf={session.csrf}/>
    <div className="layout"><section className="panel"><h2>Processing</h2>{status?<dl>{Object.entries(status.processing).map(([k,v])=><div key={k}><dt>{k.replaceAll("_"," ")}</dt><dd>{v}</dd></div>)}</dl>:<p>Loading…</p>}</section>
    <section className="panel"><h2>Processing jobs</h2>{status?.jobs.length===0?<p>No jobs yet. Run a smoke test to verify FFmpeg and the worker.</p>:status?.jobs.map(j=><article key={j.id}><div className="job-head"><strong>{j.kind==="composition_preview"?"Composition preview":j.kind==="composition_export"?"Final export":j.kind==="source_analysis"?"Source analysis · "+(j.source_name||"Video"):"Synthetic test"}</strong><span className="state">{j.state}</span></div><small>{new Date(j.created_at).toLocaleString()} · {j.attempts} attempt(s)</small>{j.error&&<p>{j.error}</p>}{j.state==="succeeded"&&<MediaPlayer src={url(`api/jobs/${j.id}/${j.kind==="composition_export"?"export":"preview"}.mp4`)}/>}</article>)}</section></div>
  </PlaybackProvider>}
 </main>
}
createRoot(document.getElementById("root")!).render(<App/>);
