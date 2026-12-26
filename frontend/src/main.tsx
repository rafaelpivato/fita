import React, {useEffect,useState} from "react";
import {createRoot} from "react-dom/client";
import "./style.css";
import {PlaybackProvider} from "./MediaPlayer";
import {Workspace} from "./Workspace";
import {ProcessingSettings,StoragePanel,JobHistory} from "./Management";

type Session = { initialized:boolean; authenticated:boolean; username:string|null; csrf:string };
import {useRoute} from "./navigation";
import {request as api, useResource} from "./api";
import {MusicLibrary} from "./MusicLibrary";

const navigation = [
  ["projects", "Projects", "M3 6h7l2 2h9v12H3z M3 10h18"],
  ["library", "Library", "M9 17V5l11-2v12 M9 9l11-2 M9 17a3 3 0 1 1-3-3h3 M20 15a3 3 0 1 1-3-3h3"],
  ["activity", "Activity", "M2 12h5l3-9 4 18 3-9h5"],
  ["settings", "Settings", "M3 6h4m4 0h10M3 12h11m4 0h3M3 18h6m4 0h8 M7 4h4v4H7z M14 10h4v4h-4z M9 16h4v4H9z"]
];

function Settings({csrf}:{csrf:string}) {
 const {data,error,refresh}=useResource<{processing:Record<string,number>}>("api/settings");
 const [busy,setBusy]=useState(false);
 const [notice,setNotice]=useState("");
 async function queue(){
   setBusy(true); setNotice("");
   try {await api("api/jobs",csrf,{}); setNotice("Diagnostic queued. Follow its progress in Activity.")}
   catch(e){setNotice((e as Error).message)}finally{setBusy(false)}
 }
 return <>
   <h1>Settings</h1>
   <div className="layout">
     {data?<ProcessingSettings csrf={csrf} processing={data.processing}/>:error?<p role="alert">{error} <button onClick={refresh}>Retry</button></p>:<p>Loading profiles…</p>}
     <div className="stack">
       <StoragePanel csrf={csrf}/>
       <section className="panel">
         <h2>Diagnostics</h2>
         <p>Check the worker with a short synthetic video.</p>
         <button className="quiet" disabled={busy} onClick={queue}>Run test</button>
         {notice&&<p role="status">{notice} <a href="#/activity">Open activity</a></p>}
       </section>
     </div>
   </div>
 </>
}

function App(){
 const [session,setSession]=useState<Session|null>(null);
 const route=useRoute();
 const [username,setUsername]=useState("");
 const [password,setPassword]=useState("");
 const [confirmation,setConfirmation]=useState("");
 const [error,setError]=useState("");
 const [busy,setBusy]=useState(false);
 const refresh=()=>api<Session>("api/session").then(setSession).catch(e=>setError(e.message));
 useEffect(()=>{
  const expired=()=>{setError("Please sign in again.");void refresh()};
  window.addEventListener("fita:expired",expired);
  void refresh();
  return ()=>window.removeEventListener("fita:expired",expired);
 },[]);
 async function submit(e:React.FormEvent){
  e.preventDefault();if(!session)return;
  setBusy(true);setError("");
  try{await api(session.initialized?"api/login":"api/setup",session.csrf,{username,password,password_confirmation:confirmation});setPassword("");setConfirmation("");await refresh()}catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 async function logout(){
  if(!session)return;setError("");
  try{await api("api/logout",session.csrf,{});await refresh()}catch(e){setError((e as Error).message)}
 }
 return <>
  <header><div className="bar">
    <a className="brand" href="#/projects" aria-label="Fita home">
      <svg width="29" height="29" viewBox="0 0 30 30" aria-hidden="true"><rect width="30" height="30" rx="9" fill="currentColor"/><path d="M7 6h13L7 20zM23 24H10l13-14z" fill="#0e1519"/></svg>fita
    </a>
    {session?.authenticated&&<>
      <nav aria-label="Main">{navigation.map(([id,label,path])=>
        <a key={id} href={"#/"+id} aria-current={route.area===id?"page":undefined}>
          <svg width="21" height="21" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d={path}/></svg>{label}
        </a>)}</nav>
      <button className="quiet" onClick={logout}>Sign out</button>
    </>}
  </div></header>
  <main id="content" tabIndex={-1}>
  {error&&<p role="alert" className="error">{error}</p>}
  {!session?<p>Connecting to Fita…</p>:!session.authenticated?<section className="login">
    <div className="eyebrow">Private workspace</div><h1>{session.initialized?"Welcome back.":"Set up Fita."}</h1>
    <p>{session.initialized?"Unlock your audiovisual workspace.":"Create the first administrator account. Use the same account to authorize ChatGPT."}</p>
    <form onSubmit={submit}><label htmlFor="username">Username</label><input id="username" autoComplete="username" maxLength={150} value={username} onChange={e=>setUsername(e.target.value)} required/><label htmlFor="password">Password</label><input id="password" type="password" autoComplete={session.initialized?"current-password":"new-password"} minLength={session.initialized?1:12} maxLength={256} value={password} onChange={e=>setPassword(e.target.value)} required/>
    {!session.initialized&&<><label htmlFor="confirmation">Confirm password</label><input id="confirmation" type="password" autoComplete="new-password" minLength={12} maxLength={256} value={confirmation} onChange={e=>setConfirmation(e.target.value)} required/></>}
    <button disabled={busy}>{busy?"Please wait…":session.initialized?"Unlock":"Create workspace"}</button></form>
  </section>:<PlaybackProvider>
    {route.area==="projects"?<Workspace csrf={session.csrf} route={route} username={session.username!}/>:
     route.area==="library"?<MusicLibrary key={route.music} csrf={session.csrf} musicId={route.music}/>:
     route.area==="activity"?<><h1>Activity</h1><JobHistory csrf={session.csrf}/></>:
     route.area==="settings"?<Settings csrf={session.csrf}/>:
     <p role="alert">Unknown link. <a href="#/projects">Open projects</a></p>}
  </PlaybackProvider>}
 </main></>
}
createRoot(document.getElementById("root")!).render(<App/>);
