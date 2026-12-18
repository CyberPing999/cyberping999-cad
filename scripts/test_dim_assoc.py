"""Offline association tests with throwaway geometry. No desktop session needed."""
from pathlib import Path
from tempfile import TemporaryDirectory
import math
import ezdxf
from cad_order import Drawing, export_dwg, read_dwg, audit_links, resolved_values, inspect_native

def rejected(call):
    try:call()
    except ValueError:return
    raise AssertionError("Expected a rejected link")

def run(folder, version):
    d=Drawing(.5)
    wire=d.m.add_lwpolyline([(0,0,0),(80,0,0),(80,16,0),(60,16,-1),
                            (60,24,0),(80,24,0),(80,50,0),(0,50,0)],format='xyb',close=True,dxfattribs={'layer':'OUTLINE'})
    inner=d.circle((28,22),8)
    outer=d.circle((28,22),16)
    d.radius_pair(inner,outer)
    d.slot_mark((60,20),4)
    d.dim((0,0),(80,0),-8)
    d.dim((0,0),(0,50),-8,'y')
    d.dim((60,24),(80,24),30)
    a=d.m.add_radius_dim(center=(60,20),radius=4,location=(49,18),dimstyle='ORDER_MM')
    a.render()
    d.bind(a.dimension,(wire,4))
    ang=d.m.add_angular_dim_3p(base=(71,9),center=(80,0),p1=(80,16),p2=(0,0),dimstyle='ORDER_MM')
    ang.render()
    d.bind(ang.dimension,(wire,2),(wire,1),(wire,1))
    dx=d.save(folder/(version+'.dxf'),require_all=True)
    dw=export_dwg(dx,version,'acadts',learn=False)
    assert len(inspect_native(dw)['links'])==7
    r=ezdxf.readfile(read_dwg(dw))
    assert audit_links(r,require_all=True)==audit_links(d.doc,require_all=True)
    original=resolved_values(r)
    assert len(original)==7
    r.entitydb[inner.dxf.handle].dxf.radius=5.
    delta=resolved_values(r)
    assert sorted((round(original[h],5),round(v,5)) for h,v in delta.items() if abs(original[h]-v)>1e-6)==[(4.,5.)]
    rejected(lambda:audit_links(r))
    r.entitydb[inner.dxf.handle].dxf.radius=4.
    pl=r.entitydb[wire.dxf.handle]
    pl[4]=(58,24)
    vals=resolved_values(r)
    assert any(math.isclose(v,22) and math.isclose(original[h],20) for h,v in vals.items())
    pl[4]=(60,24)
    r.entitydb[inner.dxf.handle].set_reactors([])
    rejected(lambda:audit_links(r))
    print(version,'association OK')

def negative(folder):
    d=Drawing()
    d.line((0,0),(25,0))
    d.line((0,0),(0,25))
    d.dim((0,0),(25,0),-5)
    rejected(lambda:d.save(folder/'ambiguous.dxf',require_all=True))
    d=Drawing()
    d.rect(0,0,15,20)
    d.dim((0,0),(19,0),-5)
    rejected(lambda:d.save(folder/'dangling.dxf',require_all=True))
    d=Drawing()
    d.line((0,0),(10,0))
    d.dim((0,0),(10,0),-5).dxf.text='10'
    rejected(lambda:d.save(folder/'manual.dxf',require_all=True))
    print('ambiguous, nonexistent and fixed labels blocked')

if __name__=='__main__':
    with TemporaryDirectory() as temp:
        negative(Path(temp))
        for ver in ('R2010','R2013','R2018'):run(Path(temp),ver)
