import React,{createContext,useContext,useEffect,useId,useRef,useState} from "react";

type Selection={active:string|null;select:(id:string|null)=>void};
const Playback=createContext<Selection>({active:null,select:()=>{}});
export function PlaybackProvider({children}:{children:React.ReactNode}){
 const [active,select]=useState<string|null>(null);
 return <Playback.Provider value={{active,select}}>{children}</Playback.Provider>;
}
const fullFileLimit=32*1024*1024;

// Do not open media connections for every job or duplicate source preview.
// One player across both the workspace and processing history at a time.
type ReviewControls = {
  position:number; onTime:(ms:number)=>void;
  seek:{ms:number}|null;
};
export function MediaPlayer({src,label="Play video",review}:{src:string;label?:string;review?:ReviewControls}){
 const id=useId();
 const {active,select}=useContext(Playback);
 const selected=!!review||active===id;
 const [error,setError]=useState("");
 const [fullFile,setFullFile]=useState(false);
 const [objectUrl,setObjectUrl]=useState<string|null>(null);
 const [loading,setLoading]=useState(false);
 const videoRef=useRef<HTMLVideoElement>(null);
 const initialPosition=useRef(review?.position??0);
 const seek=review?.seek;
 useEffect(()=>{
   if (!seek) return;
   initialPosition.current=seek.ms;
   const video=videoRef.current;
   if (video && video.readyState>=1) video.currentTime=seek.ms/1000;
 },[seek]);
 useEffect(()=>{
   if(!selected){setError("");setFullFile(false);setObjectUrl(null);setLoading(false);return;}
   if(!fullFile)return;
   const controller=new AbortController();
   let object:string|null=null;
   setLoading(true);setError("");
   void (async()=>{
     try{
       const res=await fetch(src,{credentials:"same-origin",signal:controller.signal});
       if(!res.ok)throw new Error("Download failed ("+res.status+")");
       const length=Number(res.headers.get("Content-Length"));
       if((length>fullFileLimit)||!res.body)throw new Error("File too large to load into memory. Use Download instead.");
       const reader=res.body.getReader();const chunks:Uint8Array<ArrayBuffer>[]=[];let total=0;
       while(true){
         const {done,value}=await reader.read();if(done)break;
         total+=value.byteLength;
         if(total>fullFileLimit){await reader.cancel();throw new Error("File too large to load into memory. Use Download instead.");}
         chunks.push(new Uint8Array(value));
       }
       if(controller.signal.aborted)return;
       object=URL.createObjectURL(new Blob(chunks,{type:"video/mp4"}));setObjectUrl(object);
     }catch(e){if(!controller.signal.aborted)setError((e as Error).message)}
     finally{if(!controller.signal.aborted)setLoading(false)}
   })();
   return()=>{controller.abort();if(object)URL.revokeObjectURL(object);setObjectUrl(null)};
 },[selected,fullFile,src]);
 useEffect(()=>{
   const element=videoRef.current;
   return()=>{if(element){element.pause();element.removeAttribute("src");element.load();}};
 },[selected,src,fullFile,objectUrl,loading]);
 return <div className="media-player">
   {!selected?<button className="quiet" onClick={()=>{setError("");select(id)}}>{label}</button>:<>
     {loading?<p role="status">Loading video…</p>:(!fullFile||objectUrl)&&<video ref={videoRef} key={objectUrl||src} controls playsInline autoPlay={!review}
       onLoadedMetadata={e=>{if(review&&initialPosition.current)e.currentTarget.currentTime=initialPosition.current/1000}}
       onTimeUpdate={e=>{if(review&&e.currentTarget.readyState>=1){
         const ms=Math.round(e.currentTarget.currentTime*1000);
         initialPosition.current=ms;
         review.onTime(ms);
       }}}
       preload="metadata" src={objectUrl||src} onError={()=>setError("The player could not open this video. Try loading the complete file or downloading it.")}/>}
     {error&&<p role="alert" className="error">{error}</p>}
     <div className="media-actions">
       {!fullFile&&<button className="quiet" onClick={()=>{setError("");setFullFile(true)}}>Load complete file</button>}
       {fullFile&&!loading&&<button className="quiet" onClick={()=>{setError("");setFullFile(false)}}>Try streaming</button>}
       {!review&&<button className="quiet" onClick={()=>select(null)}>Close player</button>}
     </div>
   </>}
   {!review&&<a href={src+"?download=1"}>Download MP4</a>}
 </div>
}
