import React,{useEffect,useMemo,useRef,useState} from "react";

type Metadata={origin?:string;creator?:string;permissions?:string;source_url?:string;attribution?:string;permitted_uses?:string;mood?:string;genre?:string;energy?:number;bpm?:number;tags?:string[]};
export type MusicAsset={id:string;name:string;duration_ms:number;size_bytes:number;mime_type:string;catalog_key?:string|null;metadata?:Metadata};
type CatalogTrack={id:string;name:string;duration_ms:number;music_id:string|null;metadata:Metadata};
type Track={key:string;name:string;duration:number;meta:Metadata;assetId?:string;catalogId?:string;src:string};
const url=(path:string)=>new URL(path,document.baseURI).href;
const moods=["rhythmic","upbeat","calm","suspenseful","neutral","urban","party","energetic","playful","lifestyle"];
const favoriteKey="fita.music.favorites.v1";
const label=(value:string)=>value.charAt(0).toUpperCase()+value.slice(1);
const clock=(ms:number)=>{const seconds=Math.max(0,Math.round(ms/1000)); return Math.floor(seconds/60)+":"+String(seconds%60).padStart(2,"0")};
const energyLabel=(energy:number)=>energy<=2?"Low":energy===3?"Medium":"High";
function readFavorites():string[]{
 try{const data:unknown=JSON.parse(localStorage.getItem(favoriteKey)||"[]");return Array.isArray(data)?data.filter((v):v is string=>typeof v==="string"):[];}catch{return [];}
}
function Provenance({meta}:{meta:Metadata}){
 return <dl className="music-provenance">
   {meta.creator&&<div><dt>Creator</dt><dd>{meta.creator}</dd></div>}
   {meta.origin&&<div><dt>Origin</dt><dd>{meta.origin==="bundled_generated"?"Original generated audio":meta.origin==="owner_upload"?"Owner upload":meta.origin}</dd></div>}
   <div><dt>Permission</dt><dd>{meta.permissions||"Owner confirmed permission; details not recorded."}</dd></div>
   {meta.permitted_uses&&<div><dt>Uses</dt><dd>{meta.permitted_uses}</dd></div>}
   {meta.attribution&&<div><dt>Attribution</dt><dd>{meta.attribution}</dd></div>}
   {meta.source_url&&<div><dt>Source</dt><dd><a href={meta.source_url} target="_blank" rel="noreferrer">Source reference</a></dd></div>}
 </dl>;
}
function Glyph({name}:{name:"play"|"pause"|"heart"|"upload"|"search"}){
 return <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
 {name==="play"?<path d="m9 5 11 7-11 7z" fill="currentColor" stroke="none"/>:name==="pause"?<><path d="M9 5v14M15 5v14" strokeWidth="3"/></>:name==="heart"?<path d="M20.8 8.7c0 4.8-8.8 10-8.8 10S3.2 13.5 3.2 8.7a4.4 4.4 0 0 1 8.8-1 4.4 4.4 0 0 1 8.8 1Z"/>:name==="upload"?<><path d="M12 16V4m-5 5 5-5 5 5M4 16v4h16v-4"/></>:<><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 4.5 4.5"/></>}
 </svg>;
}

export function MusicLibrary({csrf,musicId}:{csrf:string;musicId?:string}){
 const [assets,setAssets]=useState<MusicAsset[]>([]);
 const [catalog,setCatalog]=useState<CatalogTrack[]>([]);
 const [linked,setLinked]=useState(musicId);
 const [query,setQuery]=useState("");
 const [mood,setMood]=useState("");
 const [genre,setGenre]=useState("");
 const [energy,setEnergy]=useState("");
 const [favoritesOnly,setFavoritesOnly]=useState(false);
 const [favorites,setFavorites]=useState<string[]>(readFavorites);
 const [selected,setSelected]=useState<string|null>(null);
 const [approved,setApproved]=useState(false);
 const [uploadOpen,setUploadOpen]=useState(false);
 const [file,setFile]=useState<File|null>(null);
 const [authorized,setAuthorized]=useState(false);
 const [busy,setBusy]=useState(false);
 const [loading,setLoading]=useState(true);
 const [error,setError]=useState("");
 const [notice,setNotice]=useState("");
 const [current,setCurrent]=useState<Track|null>(null);
 const [playing,setPlaying]=useState(false);
 const player=useRef<HTMLAudioElement|null>(null);
 const activeKey=useRef<string|null>(null);
 async function refresh(){
  const [libraryResponse,catalogResponse]=await Promise.all([fetch(url("api/music"),{credentials:"same-origin"}),fetch(url("api/music/catalog"),{credentials:"same-origin"})]);
  if(!libraryResponse.ok||!catalogResponse.ok)throw new Error("Could not load the music library");
  const data=await libraryResponse.json() as {music:MusicAsset[]};
  const list=await catalogResponse.json() as {tracks:CatalogTrack[]};
  setAssets(data.music);setCatalog(list.tracks);
 }
 useEffect(()=>{void refresh().catch(e=>setError(e.message)).finally(()=>setLoading(false))},[csrf]);
 useEffect(()=>{try{localStorage.setItem(favoriteKey,JSON.stringify(favorites))}catch{/* Playback remains available when storage is disabled. */}},[favorites]);
 useEffect(()=>{const audio=player.current;return()=>{if(audio){audio.pause();audio.removeAttribute("src");audio.load()}}},[]);
 const tracks=useMemo<Track[]>(()=>{
  const catalogIds=new Set(catalog.map(a=>a.id));
  const existing:Track[]=catalog.map(a=>({key:"catalog:"+a.id,name:a.name,duration:a.duration_ms,meta:a.metadata,assetId:a.music_id||undefined,catalogId:a.id,src:url("api/music/catalog/"+a.id+"/preview")}));
  const uploads:Track[]=assets.filter(a=>!a.catalog_key||!catalogIds.has(a.catalog_key)).map(a=>({key:"asset:"+a.id,name:a.name.replace(/\.(mp3|wav|m4a|aac|flac|ogg|opus|mka)$/i,""),duration:a.duration_ms,meta:a.metadata||{},assetId:a.id,src:url("api/music/"+a.id+"/original")}));
  // Surface the new tracks first. Imported catalog items retain their original, stable key.
  return [...existing].reverse().concat(uploads);
 },[assets,catalog]);
 const moodOptions=[...new Set(tracks.map(t=>t.meta.mood).filter((m):m is string=>!!m))];
 const genreOptions=[...new Set(tracks.map(t=>t.meta.genre).filter((g):g is string=>!!g))].sort();
 const shown=tracks.filter(t=>(!linked||t.assetId===linked)&&(!mood||t.meta.mood===mood)&&(!genre||t.meta.genre===genre)&&(!energy||!!t.meta.energy&&energyLabel(t.meta.energy)===energy)&&(!favoritesOnly||favorites.includes(t.key))&&query.trim().toLowerCase().split(/\s+/).every(word=>(t.name+" "+JSON.stringify(t.meta)).toLowerCase().includes(word)));
 function toggleFavorite(key:string){setFavorites(old=>old.includes(key)?old.filter(x=>x!==key):[...old,key])}
 function play(track:Track){
  const a=player.current;if(!a)return;
  setError("");
  if(activeKey.current===track.key&&!a.paused){a.pause();return;}
  if(activeKey.current!==track.key){a.pause();activeKey.current=track.key;a.src=track.src;setCurrent(track)}
  if(a.ended)a.currentTime=0;
  // Keep play() in this user gesture (important on mobile Safari).
  void a.play().catch(e=>{if(activeKey.current===track.key&&e.name!=="AbortError"){setPlaying(false);setError("Could not play this preview. Try again.")}});
 }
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
   const data=new FormData(form),raw=Object.fromEntries(data.entries());
   const metadata:Metadata={};
   for(const key of ["creator","permissions","source_url","attribution","permitted_uses","mood","genre"] as const)if(raw[key])metadata[key]=String(raw[key]);
   if(raw.bpm)metadata.bpm=Number(raw.bpm);
   if(raw.energy)metadata.energy=Number(raw.energy);
   if(raw.tags)metadata.tags=String(raw.tags).split(",").map(t=>t.trim()).filter(Boolean);
   data.set("file",file);data.set("authorized","true");data.set("metadata",JSON.stringify(metadata));
   const response=await fetch(url("api/music"),{method:"POST",credentials:"same-origin",headers:{"X-CSRFToken":csrf},body:data});
   const result=await response.json().catch(()=>({error:"Unexpected response"}));
   if(!response.ok)throw new Error(result.error||"Upload failed");
   setFile(null);setAuthorized(false);form.reset();setUploadOpen(false);await refresh();setNotice("Added to the local music library.");
  }catch(e){setError((e as Error).message)}finally{setBusy(false)}
 }
 return <section className="panel music-library">
  <div className="music-heading"><h2>Music library</h2><div className="music-heading-actions"><button type="button" className="quiet music-icon-action" onClick={()=>setUploadOpen(v=>!v)} aria-expanded={uploadOpen}><Glyph name="upload"/> Upload audio</button><button type="button" className="quiet" disabled={busy} onClick={()=>void refresh().catch(e=>setError(e.message))}>Refresh</button></div></div>
  {error&&<p role="alert" className="error">{error}</p>}
  {notice&&<p role="status">{notice}</p>}
  {uploadOpen&&<div className="music-upload"><form onSubmit={upload}>
    <label htmlFor="audioUpload">Audio file</label>
    <input type="file" id="audioUpload" accept="audio/*,.mp3,.wav,.m4a,.aac,.flac,.ogg,.opus,.mka" required disabled={busy} onChange={e=>setFile(e.target.files?.[0]||null)}/>
    <details><summary>Optional provenance &amp; tags</summary><div className="music-fields">
      <label>Creator<input name="creator" maxLength={500}/></label><label>Mood<select name="mood"><option value="">Unspecified</option>{moods.map(m=><option key={m} value={m}>{label(m)}</option>)}</select></label>
      <label>Genre<input name="genre" maxLength={80}/></label><label>Energy<select name="energy"><option value="">Unspecified</option>{[1,2,3,4,5].map(n=><option key={n} value={n}>{n} · {energyLabel(n)}</option>)}</select></label>
      <label>License / permission<input name="permissions" maxLength={1000}/></label><label>Source URL<input name="source_url" type="url" maxLength={500}/></label>
      <label>Attribution<input name="attribution" maxLength={500}/></label><label>Permitted uses<input name="permitted_uses" maxLength={1000}/></label>
      <label>BPM (if known)<input name="bpm" type="number" min={20} max={300}/></label><label>Tags (comma separated)<input name="tags" maxLength={500}/></label>
    </div></details>
    <label className="authorization"><input type="checkbox" checked={authorized} required disabled={busy} onChange={e=>setAuthorized(e.target.checked)}/> I have permission to use this audio.</label>
    <div className="button-row"><button disabled={busy||!file||!authorized}>{busy?"Uploading…":"Add to library"}</button><button type="button" className="quiet" disabled={busy} onClick={()=>{setUploadOpen(false);setFile(null);setAuthorized(false)}}>Cancel</button></div>
  </form></div>}
  <div className="music-discovery">
   <label className="music-search"><Glyph name="search"/><input aria-label="Search music" value={query} onChange={e=>setQuery(e.target.value)} maxLength={200} placeholder="Search tracks, genres or moods"/></label>
   <div className="music-mood-chips" aria-label="Mood filter">
    <button type="button" aria-pressed={!mood} className={!mood?"active":"quiet"} onClick={()=>setMood("")}>All moods</button>
    {moodOptions.map(m=><button type="button" key={m} aria-pressed={mood===m} className={mood===m?"active":"quiet"} onClick={()=>setMood(mood===m?"":m)}>{label(m)}</button>)}
   </div>
   <div className="music-refinements">
    <label>Genre<select value={genre} onChange={e=>setGenre(e.target.value)}><option value="">All genres</option>{genreOptions.map(g=><option key={g} value={g}>{g}</option>)}</select></label>
    <label>Energy<select value={energy} onChange={e=>setEnergy(e.target.value)}><option value="">Any energy</option>{["Low","Medium","High"].map(e=><option key={e}>{e}</option>)}</select></label>
    <button type="button" aria-pressed={favoritesOnly} className={favoritesOnly?"music-icon-action":"quiet music-icon-action"} onClick={()=>setFavoritesOnly(v=>!v)}><Glyph name="heart"/> Favorites</button>
   </div>
  </div>
  <div className="music-now-playing" hidden={!current}>
   <div className="music-now-title"><small>Now playing</small><strong>{current?.name}</strong></div>
   <audio ref={player} controls preload="none" onPlay={()=>setPlaying(true)} onPause={()=>setPlaying(false)} onEnded={()=>setPlaying(false)} onError={()=>{if(activeKey.current){setPlaying(false);setError("Could not load this preview.")}}} aria-label={current?"Preview "+current.name:"Music preview"}/>
  </div>
  {linked&&<p>Showing the track from Activity. <a href="#/library" onClick={()=>setLinked(undefined)}>Show all tracks</a></p>}
  <div className="music-results"><small>{loading?"Loading tracks…":shown.length+" of "+tracks.length+" tracks"}</small>{!loading&&(query||mood||genre||energy||favoritesOnly)&&<button className="quiet" type="button" onClick={()=>{setQuery("");setMood("");setGenre("");setEnergy("");setFavoritesOnly(false)}}>Clear filters</button>}</div>
  <div className="music-list">
   {!loading&&shown.length===0&&<p>No matching tracks.</p>}
   {shown.map(t=>{const active=current?.key===t.key&&playing;const favorite=favorites.includes(t.key);return <article className={"music-track"+(current?.key===t.key?" selected":"")} key={t.key}>
    <div className="music-track-row">
     <button type="button" className="music-play" aria-label={(active?"Pause ":"Play ")+t.name} onClick={()=>play(t)}><Glyph name={active?"pause":"play"}/></button>
     <div className="music-track-main"><strong>{t.name}</strong><small>{[t.meta.genre,t.meta.mood&&label(t.meta.mood),t.meta.energy&&energyLabel(t.meta.energy)+" energy",t.meta.bpm&&t.meta.bpm+" BPM"].filter(Boolean).join(" · ")||"Uploaded audio"}</small></div>
     <span className="music-length">{clock(t.duration)}</span>
     <button className={"quiet music-favorite"+(favorite?" favorited":"")} type="button" aria-label={(favorite?"Remove from":"Add to")+" favorites: "+t.name} aria-pressed={favorite} onClick={()=>toggleFavorite(t.key)}><Glyph name="heart"/></button>
    </div>
    <details className="music-track-details"><summary>{t.assetId?"Ready to use · Details":"Details & use"}</summary>
      {!!t.meta.tags?.length&&<p className="source-meta">{t.meta.tags.join(" · ")}</p>}
      <Provenance meta={t.meta}/>
      {t.assetId?<><div className="id-line"><small>Music ID</small><code>{t.assetId}</code></div><a href={url("api/music/"+t.assetId+"/original?download=1")}>Download original audio</a></>:t.catalogId&&<div className="music-approval">
       {selected===t.catalogId?<><label className="authorization"><input type="checkbox" checked={approved} onChange={e=>setApproved(e.target.checked)}/> I reviewed the provenance and have permission to use this track.</label><div className="button-row"><button disabled={busy||!approved} onClick={()=>void importTrack(t.catalogId!)}>Add to reusable library</button><button type="button" className="quiet" disabled={busy} onClick={()=>{setSelected(null);setApproved(false)}}>Cancel</button></div></>:<button type="button" className="quiet" disabled={busy} onClick={()=>{setSelected(t.catalogId!);setApproved(false)}}>Add to reusable library</button>}
      </div>}
    </details>
   </article>})}
  </div>
 </section>
}
