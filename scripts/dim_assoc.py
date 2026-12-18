"""Model-space planar dimension links. Bind only measured snaps on actual, unambiguous geometry."""
from dataclasses import dataclass
import math
from ezdxf.entities import DXFTagStorage
from ezdxf.lldxf.extendedtags import ExtendedTags
from ezdxf.math import Vec3, bulge_to_arc

TOL = 1e-6
KEY = 'ACAD_DIMASSOC'
VAR = 'AcDbVariableDictionary'

@dataclass(frozen=True)
class Snap:
    handle: str
    mode: int
    marker: int
    point: Vec3
    param: float = 0.
    radius: float = 0.

def features(e):
    """A lightweight polyline uses 1-based segment markers, including its closing segment."""
    kind = e.dxftype()
    h = e.dxf.handle
    if kind not in ('LINE','ARC','CIRCLE','LWPOLYLINE'):return
    if not Vec3(e.dxf.get('extrusion', (0,0,1))).isclose((0,0,1)): return
    if kind in ('CIRCLE','ARC'):
        if abs(e.dxf.center.z) > TOL: return
        yield Snap(h,3,0,e.dxf.center,0.,e.dxf.radius)
        if kind=='ARC':
            yield Snap(h,13,0,e.start_point,math.radians(e.dxf.start_angle))
            yield Snap(h,1,0,e.end_point,math.radians(e.dxf.end_angle))
        return
    if kind=='LINE':
        pairs=[(0,e.dxf.start,e.dxf.end,0.)]
    elif kind=='LWPOLYLINE':
        if abs(e.dxf.elevation)>TOL:return
        pts=list(e.get_points('xyb'))
        if e.closed:pts.append(pts[0])
        pairs=[(i+1,Vec3(a[:2]),Vec3(b[:2]),a[2]) for i,(a,b) in enumerate(zip(pts,pts[1:]))]
    else:return
    for i,a,b,bulge in pairs:
        if max(abs(a.z),abs(b.z))>TOL or a.distance(b)<=TOL:continue
        yield Snap(h,13,i,a)
        yield Snap(h,1,i,b,1.)
        if bulge:
            c,_,_,r=bulge_to_arc(a,b,bulge)
            yield Snap(h,3,i,Vec3(c),0.,r)
        else:
            yield Snap(h,2,i,a.lerp(b),.5)

def _attach(e, refs):
    doc=e.doc
    ext=(e.get_extension_dict() if e.has_extension_dict else e.new_extension_dict()).dictionary
    if KEY in ext:raise ValueError('保留已有标注关联')
    if not len(ext):ext._value_code=360
    owner=ext.dxf.handle
    tags=[(0,'DIMASSOC'),(5,doc.entitydb.next_handle()),(102,'{ACAD_REACTORS'),(330,owner),(102,'}'),
          (330,owner),(100,'AcDbDimAssoc'),(330,e.dxf.handle),(90,sum(1<<i for i in refs)),(70,0),(71,0)]
    for i,s in sorted(refs.items()):
        tags.extend([(1,'AcDbOsnapPointRef'),(72,s.mode),(331,s.handle),(73,2),(91,s.marker),
                     (40,float(s.param)),(10,s.point.x),(20,s.point.y),(30,s.point.z),(75,0)])
    text=''.join(f'{k}\n{v}\n' for k,v in tags)
    obj=DXFTagStorage.load(ExtendedTags.from_text(text),doc)
    doc.entitydb.add(obj)
    doc.objects.add_object(obj)
    ext.add(KEY,obj)
    for h in set([e.dxf.handle]+[s.handle for s in refs.values()]):
        doc.entitydb[h].append_reactor_handle(obj.dxf.handle)
    return obj

def _enable(doc):
    doc.classes.add_class('DIMASSOC')
    doc.header['$DIMASSOC']=2
    var=doc.rootdict.get_required_dict(VAR)
    if doc.rootdict.dxf.handle not in var.get_reactors():
        var.append_reactor_handle(doc.rootdict.dxf.handle)
    var.set_or_add_dict_var('DIMASSOC','2')
    var['DIMASSOC'].set_reactors([var.dxf.handle])

def _points(dim):
    """(definition point, radius or zero) keyed by AcDbDimAssoc point index."""
    d=dim.dxf
    kind=dim.dimtype
    if kind in (0,1):
        return {0:(d.defpoint2,0),1:(d.defpoint3,0)}
    if kind==5:
        return {i:(p,0) for i,p in enumerate((d.defpoint2,d.defpoint3,d.defpoint4))}
    if kind==2:
        return {i:(p,0) for i,p in enumerate((d.defpoint2,d.defpoint3,d.defpoint4,d.defpoint))}
    if kind in (3,4):
        c=d.defpoint.lerp(d.defpoint4) if kind==3 else d.defpoint
        return {1:(c,c.distance(d.defpoint4))}
    return {}

def _match(snap,point,radius):
    return snap.point.distance(point)<TOL and (not radius or
        (snap.mode==3 and abs(radius-snap.radius)<TOL))

def _matches_target(snap,target,doc):
    if target is None:return True
    obj,marker=target if isinstance(target,tuple) else (target,None)
    return obj.doc is doc and obj.dxf.handle==snap.handle and (marker is None or marker==snap.marker)

def associate(doc,targets=None,*,require_all=False):
    """Attach new model-space links. Use targets={dim.handle:[entity or (entity,segment), ...]}."""
    dims=list(doc.modelspace().query('DIMENSION'))
    targets=targets or {}
    if set(targets)-{d.dxf.handle for d in dims}:raise ValueError('关联目标不属于当前图纸')
    snaps=[s for e in doc.modelspace() if e.dxftype() in ('CIRCLE','ARC','LINE','LWPOLYLINE')
           and e.dxf.layer.upper() not in ('AXIS','DIMS','DEFPOINTS','NOTES','CENTER') for s in features(e)]
    problems={};pending=[]
    for dim in dims:
        h=dim.dxf.handle
        if dim.has_extension_dict and KEY in dim.get_extension_dict():continue
        points=_points(dim)
        if not points or '<>' not in (dim.dxf.get('text','<>') or '<>') or not dim.get_geometry_block():
            problems[h]='非测量标注或类型不支持';continue
        which=targets.get(h,[None]*len(points))
        if len(which)!=len(points):raise ValueError('请为尺寸的每个定义点选择一个对象')
        found={}
        for (i,(p,r)),target in zip(points.items(),which):
            matches=[s for s in snaps if _match(s,p,r) and _matches_target(s,target,doc)]
            if len({s.handle for s in matches})!=1:
                problems[h]='找不到唯一捕捉对象';break
            # The two adjoining edges of the same polyline share this vertex.
            if len(matches)>1:
                modes={s.mode:s.marker for s in matches}
                parent=doc.entitydb[matches[0].handle]
                if not (len(matches)==2 and parent.dxftype()=='LWPOLYLINE'
                        and set(modes)=={13,1} and
                        (modes[13]==modes[1]+1 or (parent.closed and modes[13]==1 and modes[1]==len(parent)))):
                    problems[h]='捕捉点不唯一';break
            found[i]=matches
        if h in problems:continue
        refs={i:min(v,key=lambda s:s.mode!=13) for i,v in found.items()}
        for j in (0,2):
            if j not in found or j+1 not in found:continue
            shared=[(a,b) for a in found[j] for b in found[j+1]
                    if (a.handle,a.marker)==(b.handle,b.marker)]
            if len(shared)==1:refs[j],refs[j+1]=shared[0]
        pending.append((dim,refs))
    if (problems and require_all) or (set(problems)&set(targets)):
        raise ValueError(f'请检查标注定义点和图元 {problems}')
    if pending:
        _enable(doc)
        for dim,refs in pending:_attach(dim,refs)
    return problems

def _read(obj):
    values=list(obj.xtags.get_subclass('AcDbDimAssoc'))
    if [v.code for v in values[:5]]!=[100,330,90,70,71] or values[3].value:
        raise ValueError('不支持跨空间或未知的关联')
    flags=values[2].value
    refs={}
    fields=values[5:]
    for i in range(4):
        if not flags&(1<<i):continue
        t=fields[:8];fields=fields[8:]
        if [a.code for a in t]!=[1,72,331,73,91,40,10,75] or t[0].value!='AcDbOsnapPointRef' or t[3].value!=2 or t[7].value:
            raise ValueError('捕捉对象不完整或超出支持范围')
        refs[i]=Snap(t[2].value,t[1].value,t[4].value,Vec3(t[6].value),t[5].value)
    if not refs or fields or flags>15:raise ValueError('捕捉数量有误')
    return values[1].value,refs

def _live(doc,ref):
    target=doc.entitydb.get(ref.handle)
    if target is None:raise ValueError('关联图元丢失')
    matches=[s for s in features(target) if (s.mode,s.marker)==(ref.mode,ref.marker)]
    if len(matches)!=1:raise ValueError('无法还原目标子图元')
    return matches[0]

def resolved_values(doc):
    """Measure from the linked geometry alone, independent of cached dimension values."""
    values={}
    for obj in doc.objects.query('DIMASSOC'):
        h,refs=_read(obj)
        dim=doc.entitydb[h]
        live={i:_live(doc,s) for i,s in refs.items()}
        pts={i:s.point for i,s in live.items()}
        if dim.dimtype in (3,4):
            v=live[1].radius*(2 if dim.dimtype==3 else 1)
        elif dim.dimtype in (0,1):
            delta=pts[1]-pts[0]
            v=delta.magnitude if dim.dimtype==1 else abs(delta.dot(Vec3.from_deg_angle(dim.dxf.angle)))
        elif dim.dimtype==5:
            v=math.degrees((pts[0]-pts[2]).angle_between(pts[1]-pts[2]))
        elif dim.dimtype==2:
            v=math.degrees((pts[1]-pts[0]).angle_between(pts[3]-pts[2]))
        else:raise ValueError('不支持的关联类型')
        values[h]=v
    return values

def audit_links(doc,*,require_all=False):
    """Verify ownership, persistent reactors, subtype, vertex indices, geometry, measured values."""
    links={}
    for obj in doc.objects.query('DIMASSOC'):
        h,refs=_read(obj)
        dim=doc.entitydb.get(h)
        if dim is None or h in links or dim.dxftype()!='DIMENSION' or not dim.has_extension_dict:
            raise ValueError('标注缺失或重复关联')
        ext=dim.get_extension_dict().dictionary
        if not(ext.get(KEY) is obj and ext.dxf.hard_owned and ext.dxf.owner==h and
               obj.dxf.owner==ext.dxf.handle and ext.dxf.handle in obj.get_reactors() and
               obj.dxf.handle in dim.get_reactors()):
            raise ValueError('标注扩展字典或反向链接不完整')
        points=_points(dim)
        if points.keys()!=refs.keys():raise ValueError('关联定义点缺失')
        for i,s in refs.items():
            live=_live(doc,s)
            if obj.dxf.handle not in doc.entitydb[s.handle].get_reactors() or not _match(live,*points[i]):
                raise ValueError('关联与实物不符 '+h)
            if abs(s.param-live.param)>TOL:
                raise ValueError('捕捉参数不一致 '+h)
        if '<>' not in (dim.dxf.get('text','<>') or '<>'):
            raise ValueError('关联标注被手写数值覆盖')
        if dim.dimtype in (2,5):
            mtexts=list(dim.get_geometry_block().query('MTEXT TEXT'))
            if len(mtexts)!=1:raise ValueError('角度标注图块缺失或重复')
            label=mtexts[0].plain_text().strip().replace('%%d','°')
            if label.endswith('°'):
                from decimal import Decimal
                value=Decimal(label[:-1].replace(',','.'))
                if abs(float(value)-dim.get_measurement())>0.5*10**value.as_tuple().exponent+TOL:
                    raise ValueError('角度图块读数与测量夹角不一致')
        links[h]=tuple((i,s.handle,s.mode,s.marker,round(s.param,7),tuple(round(v,7) for v in s.point)) for i,s in refs.items())
    if links:
        var=doc.rootdict.get(VAR)
        if not var or not var.get('DIMASSOC') or var['DIMASSOC'].dxf.value!='2':
            raise ValueError('缺少关联设置')
        for h,val in resolved_values(doc).items():
            if not math.isclose(val,doc.entitydb[h].get_measurement(),abs_tol=TOL):
                raise ValueError('定义点重算不一致 '+h)
    if require_all and (not links or set(links)!={e.dxf.handle for e in doc.modelspace().query('DIMENSION')}):
        raise ValueError('仍有尺寸未关联')
    return links
