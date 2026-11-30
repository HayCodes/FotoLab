"use client";

import { ChangeEvent, useCallback, useEffect, useRef, useState } from "react";
import { UploadCloud, Image as ImageIcon, Download, SlidersHorizontal, Crop, FileText, Check, RefreshCw, AlertTriangle, Sparkles, ShieldCheck, X, Layers, ChevronDown } from "lucide-react";

type ExportType = "png" | "jpg" | "sheet-png" | "sheet-jpg" | "docx" | "pdf";
type Options = {preset:string; background:"original"|"solid";bg_color:string;copies:number;natural_retouch:boolean;framing_style:"balanced"|"strict";straighten:boolean;shoulder_balance:boolean;refine_framing:boolean;zoom:number;offset_x:number;offset_y:number};
type PhotoWarning = {code:string;severity:"warning"|"error";message:string};
class ProcessingError extends Error { constructor(message:string, public warnings:PhotoWarning[]=[]){super(message);} }
const API = process.env.NEXT_PUBLIC_API_URL ?? (process.env.NODE_ENV === "production" ? "" : "http://localhost:8000");
const PRESETS = [{id:"35x45",name:"35 × 45 mm",label:"Standard passport",details:"827 × 1063 px",copyCounts:[4,6,8]},{id:"us-2x2",name:"2 × 2 inches",label:"US passport",details:"1200 × 1200 px",copyCounts:[2]},{id:"1x1",name:"1 × 1 inch",label:"Square photo",details:"600 × 600 px",copyCounts:[1,2,3,4,5,6,7,8]},{id:"40x60",name:"40 × 60 mm",label:"Portrait ID",details:"945 × 1417 px",copyCounts:[1,2,3]},{id:"uk",name:"35 × 45 mm",label:"UK passport",details:"827 × 1063 px",copyCounts:[4,6,8]},{id:"canada",name:"50 × 70 mm",label:"Canada passport",details:"1181 × 1654 px",copyCounts:[1,2]},{id:"india",name:"2 × 2 inches",label:"India passport",details:"1200 × 1200 px",copyCounts:[2]},{id:"china",name:"33 × 48 mm",label:"China passport/visa",details:"780 × 1134 px",copyCounts:[1,2,3,4,5,6,7,8]}];
const BACKGROUNDS = [{color:"#ffffff",name:"White"},{color:"#0000ff",name:"Blue"},{color:"#d32f2f",name:"Red"}];
const initial:Options = {preset:"35x45", background:"original",bg_color:"#ffffff",copies:4,natural_retouch:true,framing_style:"balanced",straighten:true,shoulder_balance:true,refine_framing:false,zoom:1,offset_x:0,offset_y:0};
function makeForm(file:File, options:Options, exportType:ExportType){const form=new FormData();form.append("photo",file);for(const [key,value] of Object.entries({...options,export:exportType}))form.append(key,String(value));return form}
async function fetchBlob(file:File,options:Options,exportType:ExportType,signal?:AbortSignal,onWarnings?:(warnings:PhotoWarning[])=>void){
 const r=await fetch(`${API}/api/render`,{method:"POST",body:makeForm(file,options,exportType),signal});
 if(!r.ok){let message="Processing failed";let warnings:PhotoWarning[]=[];try{const {detail}=await r.json();if(typeof detail==="string")message=detail;else if(detail){message=detail.message||message;warnings=Array.isArray(detail.warnings)?detail.warnings:[]}}catch{}throw new ProcessingError(message,warnings)}
 try{onWarnings?.(JSON.parse(r.headers.get("X-Photo-Warnings")||"[]"))}catch{onWarnings?.([{code:"review_unavailable",severity:"warning",message:"Photo review information could not be read. Check the result manually."}])}
 return r.blob();
}

// Notes about edits the app made on purpose; not problems for the user to act on.
const NOTICE_CODES=new Set(["natural_retouch_enabled","shoulders_levelled","body_extended","body_adjustment_enabled","manual_framing","optional_segmentation_unavailable"]);
export default function Page(){
 const [file,setFile]=useState<File|null>(null);const [original,setOriginal]=useState("");const [preview,setPreview]=useState("");const [sheetPreview,setSheetPreview]=useState("");const [options,setOptions]=useState<Options>(initial);const [busy,setBusy]=useState(false);const [warnings,setWarnings]=useState<PhotoWarning[]>([]);const [processedKey,setProcessedKey]=useState("");const [downloading,setDownloading]=useState<ExportType|null>(null);const [error,setError]=useState("");const [tab,setTab]=useState<"edit"|"print">("edit");const [dragging,setDragging]=useState(false);const [showOriginal,setShowOriginal]=useState(false);const fileInput=useRef<HTMLInputElement>(null);const requestId=useRef(0);const downloadAbort=useRef<AbortController|null>(null);const latestKey=useRef("");
 const currentKey=file?`${file.name}:${file.size}:${file.lastModified}:${JSON.stringify(options)}`:"";
 latestKey.current=currentKey;
 const ready=!!file&&processedKey===currentKey;
 const set=<K extends keyof Options>(key:K,val:Options[K])=>setOptions(p=>({...p,[key]:val}));
 const choose=(f?:File)=>{if(!f)return;if(!["image/jpeg","image/png","image/webp"].includes(f.type)){setError("Please select a JPG, PNG, or WebP image.");return}if(f.size>15*1024*1024){setError("File exceeds the 15 MB limit.");return}const next=URL.createObjectURL(f);setOriginal(old=>{if(old)URL.revokeObjectURL(old);return next});setSheetPreview(old=>{if(old)URL.revokeObjectURL(old);return ""});setWarnings([]);setProcessedKey("");setShowOriginal(false);setFile(f);setPreview(old=>{if(old)URL.revokeObjectURL(old);return ""});setError("");setOptions(initial)};
 useEffect(()=>{
  if(!file){setBusy(false);return;}
  setBusy(true);setWarnings([]);setPreview("");setSheetPreview("");setProcessedKey("");setError("");
  const id=++requestId.current;const abort=new AbortController();
  const timer=setTimeout(async()=>{try{
   const blob=await fetchBlob(file,options,"png",abort.signal,items=>{if(id===requestId.current)setWarnings(items)});
   if(id!==requestId.current||abort.signal.aborted)return;
   setPreview(URL.createObjectURL(blob));
   // The server reuses the processed photograph; only the layout is constructed here.
   const sheet=await fetchBlob(file,options,"sheet-png",abort.signal);
   if(id!==requestId.current||abort.signal.aborted)return;
   setSheetPreview(URL.createObjectURL(sheet));setProcessedKey(currentKey);setError("");
  }catch(e){if(id===requestId.current&&!abort.signal.aborted){setError(e instanceof Error?e.message:"Image preview failed");if(e instanceof ProcessingError)setWarnings(e.warnings)}}
  finally{if(id===requestId.current)setBusy(false)}},300);
  return()=>{clearTimeout(timer);abort.abort();downloadAbort.current?.abort();requestId.current++};
 },[file,options,currentKey]);
 const download=useCallback(async(format:ExportType)=>{
  if(!file||!ready||busy)return;
  const key=currentKey;const abort=new AbortController();downloadAbort.current=abort;
  setDownloading(format);setError("");
  try{
   const data=await fetchBlob(file,options,format,abort.signal);
   if(abort.signal.aborted||latestKey.current!==key)return;
   const url=URL.createObjectURL(data);const a=document.createElement("a");a.href=url;
   a.download=`passport-studio${format==="docx"?"-4x6.docx":format==="pdf"?"-4x6.pdf":format.startsWith("sheet-")?`-4x6.${format.slice(6)}`:`.${format}`}`;
   document.body.appendChild(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }catch(e){if(!abort.signal.aborted&&latestKey.current===key){setError(e instanceof Error?e.message:"Download failed");if(e instanceof ProcessingError)setWarnings(e.warnings)}}
  finally{if(downloadAbort.current===abort){downloadAbort.current=null;setDownloading(null)}}
 },[file,options,ready,busy,currentKey]);
 useEffect(()=>()=>{if(original)URL.revokeObjectURL(original)},[original]);
 useEffect(()=>()=>{if(preview)URL.revokeObjectURL(preview)},[preview]);
 useEffect(()=>()=>{if(sheetPreview)URL.revokeObjectURL(sheetPreview)},[sheetPreview]);
 const previewSrc=showOriginal?original:preview||original;
 const shownWarnings=warnings.filter(w=>!NOTICE_CODES.has(w.code));
 return <div className="app"><aside className="sidebar"><div className="brand"><div className="brand-logo"><Crop size={23} strokeWidth={2.7}/></div><div><b>passport<span>studio</span></b></div></div><div className="side-heading">WORKSPACE</div><button className="nav active"><ImageIcon size={18}/> Photo editor <span className="nav-dot"/></button><button className="nav" onClick={()=>fileInput.current?.click()}><UploadCloud size={18}/> New photo</button><div className="side-spacer"/></aside>
 <main className="main"><header className="topbar"><div className="breadcrumb">Workspace <span>/</span> <b>Photo Editor</b></div></header>
 <div className="content"><div className="page-header"><div><h1>Create the perfect ID photo<span className="title-accent">.</span></h1></div><button className="outline-btn" onClick={()=>{setFile(null);setShowOriginal(false);setProcessedKey("");setWarnings([]);setPreview("");setSheetPreview("");setOriginal("");setOptions(initial);setError("")}}><RefreshCw size={16}/> Start over</button></div>
 <div className="workspace"><section className="preview-panel"><div className="panel-header"><h2>Photo preview</h2></div>
 <div className={`preview-stage ${dragging?"dragging":""}`} onDragOver={e=>{e.preventDefault();setDragging(true)}} onDragLeave={()=>setDragging(false)} onDrop={e=>{e.preventDefault();setDragging(false);choose(e.dataTransfer.files[0])}}>
 {file?<div className="image-area"><div className="photo-frame"><img src={previewSrc} alt="Passport photo preview"/></div>{busy&&<span className="processing"><RefreshCw size={14} className="spin"/> Updating preview</span>}<div className="preview-controls"><button onMouseDown={()=>setShowOriginal(true)} onMouseUp={()=>setShowOriginal(false)} onMouseLeave={()=>setShowOriginal(false)} onTouchStart={()=>setShowOriginal(true)} onTouchEnd={()=>setShowOriginal(false)} onTouchCancel={()=>setShowOriginal(false)}>Hold to compare original</button><button onClick={()=>fileInput.current?.click()}>Replace photo</button></div></div>:<div className="empty-state"><div className="upload-icon"><UploadCloud size={31}/></div><h3>Your photo goes here</h3><p>Upload a clear, front-facing portrait to start preparing your passport or ID photo.</p><button className="primary-btn" onClick={()=>fileInput.current?.click()}><UploadCloud size={17}/> Choose a photo</button><small>JPG, PNG or WebP · Max 15 MB</small></div>}</div>
 <div className="preview-bottom"><div/>{file&&<div className="filename">{file.name.length>24?file.name.slice(0,21)+"...":file.name}</div>}</div>
 </section>
 <section className="editor-panel"><div className="tabs"><button className={tab==="edit"?"selected":""} onClick={()=>setTab("edit")}><SlidersHorizontal size={16}/> Photo setup</button><button className={tab==="print"?"selected":""} onClick={()=>setTab("print")}><Layers size={16}/> Print layout</button></div>
 {tab==="edit"?<div className="editor-inner"><div className="field"><label>Photo size <span>Required</span></label><div className="select-wrap"><select value={options.preset} onChange={e=>setOptions(p=>({...p,preset:e.target.value,copies:PRESETS.find(x=>x.id===e.target.value)!.copyCounts.includes(p.copies)?p.copies:PRESETS.find(x=>x.id===e.target.value)!.copyCounts[0]}))}>{PRESETS.map(p=><option key={p.id} value={p.id}>{p.label} — {p.name}</option>)}</select><ChevronDown size={16}/></div><div className="field-help">{PRESETS.find(p=>p.id===options.preset)?.details} at 600 DPI</div></div>
 <div className="hr"/><div className="section-label"><span>BACKGROUND</span><Sparkles size={15}/></div><div className="field"><label>Background mode</label><div className="switcher"><button className={options.background==="original"?"active":""} onClick={()=>set("background","original")}>Keep original</button><button className={options.background==="solid"?"active":""} onClick={()=>set("background","solid")}>Replace</button></div></div>{options.background==="solid"&&<div className="field"><label>Choose background</label><div className="colors">{BACKGROUNDS.map(({color:c,name})=><button key={c} title={name} aria-label={`${name} background`} className={`color ${options.bg_color===c?"chosen":""}`} style={{background:c}} onClick={()=>set("bg_color",c)}>{options.bg_color===c&&<Check size={15} color={c==="#ffffff"?"#111":"#222"}/>}</button>)}<input aria-label="Custom background color" type="color" value={options.bg_color} onChange={e=>set("bg_color",e.target.value)}/></div></div>}
 <div className="hr"/><div className="section-label"><span>DOCUMENT PHOTO FINISH</span><ShieldCheck size={15}/></div>
 
 <label className="checkbox-line"><input type="checkbox" checked={options.natural_retouch} onChange={e=>set("natural_retouch",e.target.checked)}/> Studio skin cleanup (removes shine, evens tone)</label>
 
 <details className="framing-options"><summary>Framing options</summary>
 <label className="checkbox-line">Framing <select value={options.framing_style} onChange={e=>set("framing_style",e.target.value as "balanced"|"strict")}><option value="balanced">Studio (official head size, most shoulders)</option><option value="strict">Strict (head mid-range)</option></select></label><label className="checkbox-line"><input type="checkbox" checked={options.straighten} onChange={e=>set("straighten",e.target.checked)}/> Level head tilt (rigid rotation, face unchanged)</label><label className="checkbox-line"><input type="checkbox" checked={options.shoulder_balance} onChange={e=>set("shoulder_balance",e.target.checked)}/> Level shoulders (replaced background only; head untouched)</label>
 <label className="checkbox-line"><input type="checkbox" checked={options.refine_framing} onChange={e=>set("refine_framing",e.target.checked)}/> Use hair-aware framing when available</label>
 
 {([["Zoom","zoom",1,1.3],["Left / right","offset_x",-1,1],["Up / down","offset_y",-1,1]] as const).map(([label,key,min,max])=><div className="slider-field" key={key}><div className="slider-label"><label htmlFor={key}>{label}</label><span>{options[key].toFixed(2)}</span></div><input id={key} type="range" min={min} max={max} step="0.025" value={options[key]} onChange={e=>set(key,Number(e.target.value))}/></div>)}
 <button className="reset" onClick={()=>setOptions(p=>({...p,zoom:1,offset_x:0,offset_y:0,straighten:true,shoulder_balance:true,refine_framing:false}))}>Reset framing</button></details>
 <div className="field"><label htmlFor="copies">How many copies would you like?</label><div className="select-wrap"><select id="copies" disabled={(PRESETS.find(x=>x.id===options.preset)?.copyCounts.length??0)<2} value={options.copies} onChange={e=>set("copies",Number(e.target.value))}>{PRESETS.find(p=>p.id===options.preset)!.copyCounts.map(count=><option key={count} value={count}>{count} {count===1?"copy":"copies"}</option>)}</select><ChevronDown size={16}/></div><p className="field-help">{options.preset==="us-2x2" ? "2 copies per sheet, with space around and between them for cutting." : options.preset==="35x45" ? "Choose 4, 6 or 8 copies, with cutting space between photos." : "Exact photo dimensions are preserved, with space for cutting."}</p></div></div>:
 <div className="editor-inner"><div className="section-label"><span>4 × 6 INCH · LANDSCAPE</span><FileText size={16}/></div><div className="paper"><div className="paper-page">{sheetPreview?<img src={sheetPreview} alt={`Landscape print sheet with ${options.copies} copies`} />:<span>Upload a photo to see your print sheet</span>}</div></div><p className="field-help" style={{textAlign:"center"}}>{busy?"Preparing your layout…":`${options.copies} copies · exact photo dimensions · 600 DPI`}</p><div className="field"><label>Paper size</label><div className="static-value">6 inches wide × 4 inches tall · Landscape</div></div><p className="field-help">{options.preset==="us-2x2" ? "Two 2 × 2 inch photos, side by side with cutting space." : "Copies are arranged in balanced rows with space between photos for cutting."} Print at 100% / actual size on 4 × 6 paper.</p></div>}

 </section></div>
 {shownWarnings.length>0&&<section className="review-notes" aria-label="Photo review" role="status"><h2>Photo review</h2><ul>{shownWarnings.map(item=><li key={item.code} className={item.severity}>{item.message}</li>)}</ul></section>}
 {error&&<div className="error"><AlertTriangle size={18}/><span>{error}</span><button aria-label="Dismiss error" onClick={()=>setError("")}><X size={16}/></button></div>}
 <section className="export-section"><div className="export-heading"><div><h2>Export your photo</h2></div><span className="ready"><Check size={14}/> 600 DPI output</span></div><div className="exports"><div className="export-card"><div className="export-icon image-icon"><ImageIcon size={23}/></div><div className="export-copy"><h3>Single photograph</h3><p>High-resolution individual photo</p></div><div className="export-actions"><button disabled={!ready||busy||!!error||!!downloading} onClick={()=>download("png")}>{downloading==="png"?"Working...":"PNG"} <Download size={14}/></button><button disabled={!ready||busy||!!error||!!downloading} onClick={()=>download("jpg")}>JPG <Download size={14}/></button></div></div>
 <div className="export-card"><div className="export-icon word-icon"><FileText size={23}/></div><div className="export-copy"><h3>4 × 6 print sheet</h3><p>Landscape · your selected number of copies</p></div><div className="export-actions"><button disabled={!ready||busy||!!error||!!downloading} onClick={()=>download("docx")}>Editable Word <Download size={14}/></button><button disabled={!ready||busy||!!error||!!downloading} onClick={()=>download("pdf")}>PDF <Download size={14}/></button><button disabled={!ready||busy||!!error||!!downloading} onClick={()=>download("sheet-png")}>PNG <Download size={14}/></button></div></div></div></section>
 <footer className="footer">Check the official photo rules before submitting.</footer>
 </div></main><input ref={fileInput} type="file" accept="image/jpeg,image/png,image/webp" hidden onChange={(e:ChangeEvent<HTMLInputElement>)=>{choose(e.target.files?.[0]);e.target.value=""}}/></div>
}
