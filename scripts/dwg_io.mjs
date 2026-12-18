// Isolated file adapter. Every run sees just its input and reads no previous version.
import fs from 'node:fs';
import {DxfReader,DxfWriter,DwgReader,DwgWriter,ACadVersion,MText} from './vendor/acad-ts.mjs';
// Offline adapter for simple, single-entity OSNAP links in acad-ts 3.10.
// The DXF parser returns a per-snap template but doesn't attach it to the
// parent. Preserve group 331 for the document builder before serialisation.
import {DxfObjectsSectionReader,DxfObjectsSectionWriter,CadFileFormat} from './vendor/acad-ts.mjs';
const refNames=['firstPointRef','secondPointRef','thirdPointRef','fourthPointRef'];
function registerAssociations(){
  const rp=DxfObjectsSectionReader.prototype;
  const readPoint=rp._readOsnapPointRef,readAssoc=rp._readDimensionAssociation;
  const owner=new WeakMap();
  rp._readDimensionAssociation=function(template,...args){
    owner.set(this,template);
    try{return readAssoc.call(this,template,...args)}finally{owner.delete(this)}
  };
  rp._readOsnapPointRef=function(point){
    const template=owner.get(this);
    const parsed=readPoint.call(this,point);
    if(!template)return parsed;
    const field=refNames.find(k=>template.cadObject[k]===point);
    if(!field||template[field]||!parsed.objectHandle||point.hasLastPointRef||
       ![1,2,3,13].includes(point.objectOsnapType)) throw Error('Unsupported association target');
    parsed.objectHandles=[parsed.objectHandle];
    template[field]=parsed;
    return parsed;
  };
  // The ordinary DXF writer has no supported DIMASSOC output. Write the
  // bounded schema explicitly, validating both directions and the owner.
  const wp=DxfObjectsSectionWriter.prototype, writeObject=wp.writeObject;
  // Dictionary enumeration must also know the new codec before it queues an item.
  const supports=wp._isObjectSupported;
  wp._isObjectSupported=function(co){
    if(co.objectName!=='DIMASSOC')return supports.call(this,co);
    checkLink(co);
    return true;
  };
  wp.writeObject=function(co){
    if(co.objectName!=='DIMASSOC') return writeObject.call(this,co);
    const w=this._writer;
    checkLink(co);
    if(co.validate(CadFileFormat.DXF,this.version).length||co.extendedData.size>0)
        throw Error('Unsupported DIMASSOC extension data');
    w.write(0,'DIMASSOC');
    this.writeCommonObjectData(co);
    w.write(100,'AcDbDimAssoc'); w.writeHandle(330,co.dimension);
    w.write(90,co.associativityFlags); w.write(70,0); w.write(71,co.rotatedDimensionType);
    for (const name of refNames)if(co[name])this._writeOsnapPointRef(co[name]);
  };
}
function checkLink(co){
  const dim=co.dimension;
  if(!dim||dim.objectName!=='DIMENSION'||co.isTransSpace||!co.associativityFlags||
     !dim.xDictionary||dim.xDictionary!==co.owner||co.owner.get('ACAD_DIMASSOC')!==co||
     !dim.reactors.includes(co)||!co.reactors.includes(co.owner))
     throw Error('Broken DIMASSOC ownership '+co.handle);
  for (const [i,name] of refNames.entries()){
    const p=co[name];
    if (!!p!==!!(co.associativityFlags & (1<<i)))throw Error('Invalid snap count');
    if(!p)continue;
    if(!p.geometry||!p.geometry.reactors.includes(co)||p.geometryPath.length!==1||
       p.geometryPath[0]!==p.geometry||p.hasLastPointRef||p.intersectionGeometry.length||
       p.xrefPaths.length||![1,2,3,13].includes(p.objectOsnapType))
       throw Error('Broken or unsupported DIMASSOC geometry '+co.handle);
  }
}
registerAssociations();

const [origin, target, code, mode] = process.argv.slice(2);
const toDwg = target.endsWith('.dwg');
let styles = 0;
let reading = true;
function log(_, x) {
  const note=x.message;
  if (!reading && !toDwg && x.notificationType===-1 && note==='Object not implemented : VisualStyle') {
     styles++;return; // DWG carries these plot/display defaults, verification DXF can’t encode them.
  }
  if(x.notificationType) throw Error(note);
}
// Emit the DWG reader's angle BEFORE the AcDbRotatedDimension marker.
// The DXF helper serialized the same aligned coordinates twice. Refuse
// mismatching repeats. This only reorders tags in the temporary DXF.
function serializeForCheck(text) {
  const raw=text.replaceAll('\r\n','\n').split('\n');
  if (raw.at(-1)==='') raw.pop();
  if (raw.length%2) throw Error('Incomplete DXF tag');
  const tags=[];
  for(let k=0;k+1<raw.length;k+=2) tags.push([raw[k],raw[k+1]]);
  const out=[];
  for(let i=0;i<tags.length;i++){
    const [id,val]=tags[i];
    if(+id===100 && val==='AcDbAlignedDimension' &&
         tags[i+7]?.[1]==='AcDbAlignedDimension' && tags[i+14]?.[1]==='AcDbRotatedDimension'){
       const first=tags.slice(i,i+7);
       if(JSON.stringify(first)!==JSON.stringify(tags.slice(i+7,i+14)) ||
          first.map(t=>+t[0]).join()!=='100,13,23,33,14,24,34' ||
          +tags[i+15][0]!==50 || !Number.isFinite(+tags[i+15][1])) throw Error('Ambiguous dimension');
       out.push(...first,tags[i+15],tags[i+14]);i+=15;
    } else out.push(tags[i]);
  }
  return out.flat().join('\n')+'\n';
}
try {
  let buf=Uint8Array.from(fs.readFileSync(origin));
  const reader=toDwg?new DxfReader(buf,log):new DwgReader(buf.buffer,log);
  reader.configuration.failsafe=false;
  if(!toDwg)reader.configuration.crcCheck=true;
  const doc=reader.read();
  const shapes=Array.from(doc.modelSpace.entities);
  if(!shapes.length)throw Error('Empty model');

  // A DXF with no direction or angle means horizontal text. The DWG
  // writer otherwise serializes (0,0,0). atan2(0,0) hides this during DXF comparison.
  for(const block of doc.blockRecords) {
    for(const text of block.entities) {
      if(!(text instanceof MText)) continue;
      const {x,y,z} = text.alignmentPoint;
      const length=Math.hypot(x,y,z);
      if(!Number.isFinite(length)) throw Error("Invalid MTEXT direction");
      if(length < 1e-12) {
        if(!toDwg && mode==="verify") throw Error("Zero MTEXT direction in DWG");
        const n=text.normal;
        if(Math.abs(n.x)>1e-10 || Math.abs(n.y)>1e-10 || n.z<=0)
          throw Error("Ambiguous MTEXT direction outside XY plane");
        text.rotation=0;
      }
    }
  }
  for (const entity of shapes){
    const link=entity.xDictionary?.get('ACAD_DIMASSOC');
    if(link)checkLink(link);
  }
  reading=false;
  if(toDwg){
    doc.header.version=ACadVersion[code];
    const payload=DwgWriter.writeToBuffer(doc,null,log);
    fs.writeFileSync(target,payload,{flag:'wx'});
  }else{
    if(doc.header.version!==ACadVersion[code]) throw Error('version');
    const chunks=[];
    const dst={write(str){chunks.push(str)},flush(){},close(){}};
    DxfWriter.writeToStream(dst,doc,false,undefined,log);
    fs.writeFileSync(target,serializeForCheck(chunks.join('')),{flag:'wx'});
  }
  console.log(JSON.stringify({toDwg,entities:shapes.length,displayStyleWarnings:styles}));
}catch(e){console.error(e.stack?.slice(0,500));process.exitCode=1}
