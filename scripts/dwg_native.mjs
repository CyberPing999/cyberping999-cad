// Small local updates for existing R2010/R2013/R2018 objects. Inputs are data, never scripts.
// Serialise with acad-ts, then retain original DWG records outside the approved edit set.
import fs from 'node:fs';
import crypto from 'node:crypto';
import {CRC,DwgReader,DwgObjectWriter,DwgFileHeaderWriterAC18,DwgSectionDefinition as S,DwgHandleWriter} from './vendor/acad-ts.mjs';
const [input,task,output] = process.argv.slice(2);
const ok=(b,s)=>{if(!b)throw Error(s)};
const sha=b=>crypto.createHash('sha256').update(b).digest('hex');
function notify(_,n){if(n.notificationType)throw Error(n.message)}
function decode(buf){
 const code=Buffer.from(buf.subarray(0,6)).toString('ascii');
 ok(['AC1024','AC1027','AC1032'].includes(code),'Unsupported DWG version');
 // These two non-graphical dictionaries are read-only and always copied verbatim.
 // Validate their owner, handle, raw record, and all warning counts at both ends.
 const opaque=[],warnings=[],types=new Map([
   ['ACDBDETAILVIEWSTYLE','ACAD_DETAILVIEWSTYLE'],
   ['ACDBSECTIONVIEWSTYLE','ACAD_SECTIONVIEWSTYLE']
 ]);
 ok(Buffer.from(buf).readUInt32LE(24)===0 && Buffer.from(buf).readUInt32LE(36)===0,"Secured DWG is unsupported");
 const r=new DwgReader(Uint8Array.from(buf).buffer,(_,n)=>{
    const match=/^Unlisted object with DXF name (ACDBDETAILVIEWSTYLE|ACDBSECTIONVIEWSTYLE) has been read as an UnknownNonGraphicalObject$/.exec(n.message);
    if(match&&n.notificationType===2)warnings.push(match[1]);
    else notify(_,n);
 });
 r.configuration.keepUnknownNonGraphicalObjects=true;
 r.configuration.failsafe=false;r.configuration.crcCheck=true;
 const doc=r.read();
 const sections=new Map();
 for(const [k,d] of r._fileHeader.descriptors) {
   if(!k&&!d.compressedSize)continue;
   ok(k && (Object.values(S).includes(k)||k==='AcDb:AppInfoHistory') && (!d.encrypted || (k===S.fileDepList&&d.encrypted===2&&d.compressedCode===1)) && [1,2].includes(d.compressedCode) && d.decompressedSize>0 && d.decompressedSize<=2**20,'Encrypted or unsupported section');
   const section=r._getSectionStream(k)?.stream;
   ok(section && section.length>=d.compressedSize && d.compressedSize>0,'Invalid section '+k);
   sections.set(k,{d,data:Buffer.from(section.subarray(0,d.compressedSize))});
 }
 const stream=r._getSectionStream(S.acDbObjects);
 const objects=sections.get(S.acDbObjects).data;
 const records=new Map();
 const handles=[...r._readHandles()].sort((a,b)=>a[1]-b[1]);
 let prev=0;
 for(const [h,offset] of handles) {
   stream.position=offset;
   const size=stream.readModularShort(), ref=stream.readModularChar();
   const end=stream.position+size+2;
   ok(size>0 && ref>=0 && ref<=size*8 && offset>=prev && end<=objects.length && h>0,'Object map mismatch '+h);
   const data=objects.subarray(offset,end);
   ok(CRC.applyCrc8(0xc0c1,data.subarray(0,-2))===data.readUInt16LE(data.length-2),'Bad object checksum '+h);
   records.set(h,{offset,end,data});
   prev=end;
 }
 for(const h of records.keys()){
   const o=doc.getCadObject(h);
   if(!types.has(o?.objectName))continue;
   const owner=o.owner;
   ok(o.dxfClass?.dxfName===o.objectName && owner?.objectName==='DICTIONARY' &&
      owner.name===types.get(o.objectName) && records.has(owner.handle) &&
      owner.entryHandles.includes(h) && o.name,'Invalid read-only view style');
   opaque.push({id:h,kind:o.objectName,owner:owner.handle,name:o.name});
 }
 ok(JSON.stringify(opaque.map(x=>x.kind).sort())===JSON.stringify(warnings.sort()),'Unresolved view style');
 const prefix=Buffer.from(buf.slice(0,48));
 return {doc,sections,records,code,opaque,prefix};
}
// Ask the pinned encoder for single records only. Never re-encode style dictionaries.
function encodeSelected(a,targets){
 const writer=new DwgObjectWriter(new Uint8Array(65536),a.doc,'utf-8');
 writer.onNotification=notify;
 const records=new Map();
 for(const b of a.doc.blockRecords){
   const ents=Array.from(b.entities);
   for(let i=0;i<ents.length;i++){
     const e=ents[i];
     if(!targets.has(e.handle))continue;
     writer._prev=ents[i-1]??null;
     writer._next=ents[i+1]??null;
     const start=writer.bytesWritten;
     writer._writeEntity(e);
     ok(writer.map.get(e.handle)===start&&writer.bytesWritten>start,'Unexpected encoded record');
     records.set(e.handle,{start,end:writer.bytesWritten});
   }
 }
 ok(records.size===targets.size&&writer.map.size===targets.size,'Nested or missing records');
 const data=Buffer.from(writer.getWrittenData());
 for(const r of records.values())r.data=data.subarray(r.start,r.end);
 return {records};
}
function merge(original,edited,targets){
 const {sections,records,doc}=original;
 const raw=sections.get(S.acDbObjects).data;
 const chunks=[], offsets=new Map();
 let src=0,total=0;
 const push=v=>{chunks.push(v);total+=v.length};
 for(const [h,o] of records){
   push(raw.subarray(src,o.offset));offsets.set(h,total);
   const next=targets.has(h)?edited.records.get(h):o;
   ok(next,'Missing record '+h);
   push(next.data);src=o.end;
 }
 push(raw.subarray(src));
 const data=Buffer.concat(chunks);
 const ids=new DwgHandleWriter(doc.header.version,offsets).write(0);
 const reserve=Array.from(sections.values()).reduce((n,v)=>n+v.data.length+v.d.decompressedSize,0);
 ok(reserve<120*1024*1024,'Drawing too large for local editing');
 const dst=new Uint8Array(Math.max(2**20,reserve*3+data.length*2));
 const fw=new DwgFileHeaderWriterAC18(dst,'utf-8',doc);
 for(const [k,v] of sections){
   const part=k===S.acDbObjects?data:k===S.handles?ids:v.data;
   fw.addSection(k,part,v.d.compressedCode===2,v.d.decompressedSize);
   fw.fileHeader.descriptors.get(k).encrypted=v.d.encrypted;
 }
 fw.writeFile();
 // Preserve source version and codepage bytes, but keep the new section addresses.
 dst.set(original.prefix.subarray(0,13));
 dst.set(original.prefix.subarray(17,32),17);
 return dst.slice(0,fw.bytesWritten);
}
function verify(old,next,prepared,targets){
 ok(old.code===next.code && old.sections.size===next.sections.size && old.records.size===next.records.size,'Changed file inventory');
 for(const [k,v] of old.sections){
   const meta=next.sections.get(k)?.d;
   ok(meta && meta.encrypted===v.d.encrypted && meta.compressedCode===v.d.compressedCode &&
      meta.decompressedSize===v.d.decompressedSize,'Section flags changed '+k);
   if(k!==S.acDbObjects && k!==S.handles)
     ok(v.data.equals(next.sections.get(k)?.data),'Metadata changed '+k)
 }
 for(const [h,o] of old.records){
   const wanted=targets.has(h)?prepared.records.get(h):o;
   ok(next.records.get(h)?.data.equals(wanted.data),'Changed record '+h)
 }
}
const fields={
 LINE:['startPoint','endPoint'],ARC:['center','radius','startAngle','endAngle'],CIRCLE:['center','radius'],
 TEXT:['value','insertPoint','alignmentPoint'],MTEXT:['value','insertPoint','alignmentPoint'],
 LWPOLYLINE:['vertices'],SOLID:['firstCorner','secondCorner','thirdCorner','fourthCorner'],
 POINT:['location'],INSERT:['insertPoint'],
 DIMENSION:['definitionPoint','firstPoint','secondPoint','angleVertex','textMiddlePoint','text','leaderLength']
};
const vec=p=>('z' in p)?[p.x,p.y,p.z]:[p.x,p.y];
const prop=(e,k)=>k==='vertices'?e.vertices.map(v=>vec(v.location)):
  e[k] instanceof Object?vec(e[k]):e[k];
function inventory(a) {
 const rows=[],links=[];
 for(const b of a.doc.blockRecords)for(const e of b.entities){
   const kind=e.objectName, row={id:e.handle,kind,block:b.name,layer:e.layer?.name,layerFlags:e.layer?.layerFlags};
   for(const k of fields[kind]||[])if(k in e)row[k]=prop(e,k);
   if(kind==='DIMENSION'){row.graph=e.block?.name;row.measurement=e.measurement}
   if(kind==='INSERT')row.symbol=e.block?.name;
   if(kind==='VIEWPORT')Object.assign(row,{center:vec(e.center),height:e.height,width:e.width,status:e.status});
   if(kind==='LWPOLYLINE'){row.bulges=e.vertices.map(v=>v.bulge);row.closed=e.isClosed}
   if(kind==='TEXT')Object.assign(row,{ha:e.horizontalAlignment,va:e.verticalAlignment,rotation:e.rotation,height:e.height,style:e.style?.name});
   rows.push(row);
 }
 for(const h of a.records.keys()){
    const o=a.doc.getCadObject(h);
    if(o?.objectName!=='DIMASSOC')continue;
    const refs=[o.firstPointRef,o.secondPointRef,o.thirdPointRef,o.fourthPointRef].filter(Boolean);
    const ids=refs.flatMap(p=>[p.geometry,...(p.geometryPath||[]),...(p.intersectionGeometry||[])]).filter(Boolean).map(t=>t.handle);
    links.push({id:h,dimension:o.dimension?.handle,refs:[...new Set(ids)]});
 }
 const layouts=[...a.doc.layouts].map(l=>({name:l.name,min:vec(l.minLimits),max:vec(l.maxLimits)}));
 return {version:a.code,units:a.doc.header.insUnits,records:a.records.size,opaque:a.opaque,layouts,links,rows};
}
function assign(e,k,v){
 const num=n=>Number.isFinite(n)&&Math.abs(n)<1e12;
 function point(p,q){
   ok(Array.isArray(q)&&q.length===vec(p).length&&q.every(num),'Invalid coordinates');
   const tmp=p.constructor;
   return new tmp(...q);
 }
 if(k==='vertices'){
    ok(v.length===e.vertices.length,'No topology edits');
    v.forEach((q,i)=>{e.vertices[i].location=point(e.vertices[i].location,q)});
 }else if(k==='text'||k==='value'){
    ok(typeof v==='string'&&v.length<=4096&&!v.includes('\0')&&!v.includes('%<'),'Unsupported label');
    e[k]=v;
 }else if(typeof e[k]==='number'){
    ok(num(v)&&(k!=='radius'||v>0)&&(k!=='leaderLength'||v>=0),'Invalid scalar');e[k]=v;
 }else e[k]=point(e[k],v);
}
function close(a,b){
 if(a===b)return true;
 if(typeof a==='number'&&typeof b==='number')return Math.abs(a-b)<1e-7;
 if(a&&b&&typeof a==='object'&&typeof b==='object')
    return Object.keys(a).length===Object.keys(b).length&&Object.keys(a).every(k=>Object.hasOwn(b,k)&&close(a[k],b[k]));
 return false;
}
function linkChecks(before,snapshot,targets){
 const prior=new Map(before.rows.map(row=>[row.id,row]));
 const related=new Map();
 for(const e of snapshot.rows){
   if(!related.has(e.block))related.set(e.block,[]);
   related.get(e.block).push(e);
 }
 const hasMeasure=(value,measurement)=>{
   const label=String(value).trim().replace(/^(?:%%[cC]|[Øø⌀R])\s*/u,'');
   const m=/^(\d+(?:\.\d+)?)(?:\s*(?:mm|通孔|盲孔))?$/u.exec(label);
   return m && close(Number(m[1]),measurement);
 };
 for(const d of snapshot.rows.filter(e=>e.kind==='DIMENSION')){
   const old=prior.get(d.id);
   const graph=related.get(d.graph)||[];
   const selected=targets.has(d.id);
   const touched=graph.some(e=>targets.has(e.id));
   ok(!touched||selected,'Dimension graphics edited without parent');
   // Detect simple diameter callouts even when no explicit DIMASSOC was supplied.
   if(old.angleVertex && old.definitionPoint && old.measurement>0){
     const center=old.angleVertex.map((n,i)=>(n+old.definitionPoint[i])/2);
     for(const h of targets){
       const circle=prior.get(h);
       if(circle.kind!=='CIRCLE'||circle.block!==old.block||!close(center,circle.center)||
          !close(old.measurement,2*circle.radius))continue;
       const current=snapshot.rows.find(r=>r.id===h);
       ok(selected && close(d.measurement,2*current.radius) &&
          close(current.center,d.angleVertex.map((n,i)=>(n+d.definitionPoint[i])/2)),
          'Circle differs from dimension');
     }
   }
   if(!selected)continue;
   ok(touched && graph.some(e=>e.kind==='LINE'&&targets.has(e.id)),'Missing dimension graphics');
   const labels=graph.filter(e=>['TEXT','MTEXT'].includes(e.kind));
   ok(labels.length===1 && hasMeasure(labels[0].value,d.measurement),'Missing or inconsistent dimension label');
   ok(!d.text || /^<>(?:\s*(?:mm|通孔|盲孔))?$/u.test(d.text.trim()) || hasMeasure(d.text,d.measurement),'Inconsistent dimension override');
   if(!close(d.measurement,old.measurement)){
     ok(targets.has(labels[0].id),'Missing updated dimension label');
   }
 }

 const rows=new Map(snapshot.rows.map(row=>[row.id,row]));
 for(const l of snapshot.links){
   const changed=l.refs.some(id=>targets.has(id));
   if(!changed&&!targets.has(l.dimension))continue;
   ok(changed&&targets.has(l.dimension),'Associated object and dimension must be edited together');
   const dim=rows.get(l.dimension), ref=rows.get(l.refs[0]);
   ok(l.refs.length===1 && ref?.kind==='CIRCLE'&&dim?.angleVertex&&dim?.definitionPoint,'Unsupported association');
   const center=dim.angleVertex.map((n,i)=>(n+dim.definitionPoint[i])/2);
   ok(close(center,ref.center)&&close(dim.measurement,2*ref.radius),'Diameter differs from associated circle');
   const graphics=related.get(dim.graph)||[];
   ok(graphics.every(e=>targets.has(e.id)),'Incomplete associated dimension graphics');
   const old=prior.get(dim.id);
   const delta=dim.angleVertex.map((x,i)=>x-old.angleVertex[i]);
   const moved=(p,q)=>close(p.map((x,i)=>x+delta[i]),q);
   ok(moved(old.textMiddlePoint,dim.textMiddlePoint),'Stale dimension position');
   for(const g of graphics){
      const original=prior.get(g.id);
      const props=fields[g.kind]?.filter(k=>Array.isArray(original[k]));
      ok(props?.length && props.every(k=>moved(original[k],g[k])),'Stale associated graphics');
   }
 }
}
// Alternate encodings of a record may carry optional fields the serializer
// cannot reproduce. In that case replace only a unique, fixed-size bit span.
// The result must still decode to the requested object and pass the full audit.
function replaceScalar(original,row,set){
 const entries=Object.entries(set);
 ok(entries.length===1,'Noncanonical record requires an exact scalar edit');
 const [field,val]=entries[0];
 let old=row[field],next=val,prior,after;
 if(field==='value'){
   ok(old.length>=2&&old.length===next.length&&!old.includes('%<'),'Only equal-length plain text can be preserved here');
   prior=Buffer.from(old,'utf16le'); after=Buffer.from(next,'utf16le');
 }else{
   if(Array.isArray(next)){
      ok(['startPoint','endPoint','center','insertPoint'].includes(field),'Unsupported coordinate encoding');
      const diff=next.map((v,i)=>v===old[i]?-1:i).filter(i=>i!==-1);
      ok(diff.length===1,'Only one coordinate can be replaced here');
      old=old[diff[0]];next=next[diff[0]];
   }
   ok(Number.isFinite(old)&&Number.isFinite(next)&&![0,1].includes(old)&&![0,1].includes(next),'Unsupported scalar encoding');
   prior=Buffer.alloc(8);prior.writeDoubleLE(old);
   after=Buffer.alloc(8);after.writeDoubleLE(next);
 }
 const out=Buffer.from(original),body=out.subarray(0,-2);
 ok(body.length<65536 && prior.length===after.length,'Unsupported field size');
 const found=[];
 for(let shift=0;shift<8;shift++){
   const stream=Buffer.alloc(body.length);
   for(let i=0;i<body.length;i++)stream[i]=(body[i]<<shift)|((body[i+1]||0)>>(8-shift));
   const pos=stream.indexOf(prior);
   if(pos<0)continue;
   ok(pos>=3&&stream.indexOf(prior,pos+1)<0 && pos+prior.length+(shift?1:0)<=body.length,'Ambiguous field position');
   found.push(pos*8+shift);
 }
 ok(found.length===1,'No exact field span in source');
 for(let i=0;i<after.length*8;i++){
    const n=found[0]+i,mask=128>>(n%8);
    if(after[i>>3]&(128>>(i%8)))body[n>>3]|=mask;else body[n>>3]&=~mask;
 }
 out.writeUInt16LE(CRC.applyCrc8(0xc0c1,body),body.length);
 return out;
}
function patch(a,plan,raw){
 ok(plan.source===sha(raw)&&Array.isArray(plan.edits)&&plan.edits.length,'Stale drawing or empty plan');
 const targets=new Set();
 const before=inventory(a);

 const index=new Map(before.rows.map(row=>[row.id,row]));
 for(const {id,kind,set} of plan.edits){
   const e=a.doc.getCadObject(id),row=index.get(id);
   ok(Number.isSafeInteger(id)&&row&&row.kind===kind&&Object.hasOwn(fields,kind)&&!targets.has(id),'Unknown/duplicate edit target');
   ok(set&&Object.keys(set).length>0&&e.layer && !(e.layer.layerFlags & (4|16)),'Empty edit or locked layer');
   targets.add(id);
 }
 const sample=encodeSelected(a,targets);
 for(const {id,kind,set} of plan.edits){
   const e=a.doc.getCadObject(id),row=index.get(id);
   for(const [k,v] of Object.entries(set)){
     ok(fields[kind].includes(k)&&Object.hasOwn(row,k),'Unsupported property '+k);
     assign(e,k,v);ok(close(prop(e,k),v),'Value rejected');
   }
   if(kind==='LINE')ok(!close(vec(e.startPoint),vec(e.endPoint)),'Zero length line');
   if(kind==='MTEXT')ok(Math.hypot(...vec(e.alignmentPoint))>1e-9,'Invalid MTEXT');
   ok(!Object.keys(set).every(k=>close(row[k],set[k])),'No real change '+id);
 }
 const expected=inventory(a);linkChecks(before,expected,targets);
 const draft=encodeSelected(a,targets);
 const exactFields=[];
 for(const {id,set} of plan.edits){
    const original=a.records.get(id).data;
    if(sample.records.get(id).data.equals(original))continue;
    draft.records.get(id).data=replaceScalar(original,index.get(id),set);
    exactFields.push(id);
 }
 const result=merge(a,draft,targets);
 const check=decode(result);verify(a,check,draft,targets);
 const actual=inventory(check);
 ok(close(actual,expected),'Reopened properties differ from planned changes');
 for(const id of targets)ok(!a.records.get(id).data.equals(check.records.get(id).data),'No change on disk '+id);
 fs.writeFileSync(output,result,{flag:'wx'});
 return {exactFields,input:sha(raw),result:sha(result),changed:[...targets],untouched:a.records.size-targets.size,
         records:a.records.size,opaque:a.opaque,layouts:actual.layouts,links:actual.links,version:a.code};
}
try{
 const raw=fs.readFileSync(input);
 const a=decode(raw);
 const value=task==='inspect'?{source:sha(raw),...inventory(a)}:patch(a,JSON.parse(fs.readFileSync(task,'utf8')),raw);
 console.log(JSON.stringify(value));
}catch(e){console.error(e.message?.slice(0,400));process.exitCode=1}
