"""Offline regression for local edits. Uses temporary synthetic files only."""
import tempfile
from pathlib import Path
from cad_order import Drawing, export_dwg, inspect_native, edit_native

def run(folder,version):
    d=Drawing()
    d.rect(0,0,100,50)
    d.circle((25,25),12)
    hole=d.circle((45,30),10)
    d.dia(hole,(64,41))
    d.label((60,25),'复核 A')
    d.dim((0,0),(100,0),-12)
    source=folder/(version+'.dxf')
    d.save(source)
    f=export_dwg(source,version,'acadts',learn=False)
    before=f.read_bytes()
    a=inspect_native(f)
    assert a['units']==4 and a['version']=={'R2010':'AC1024','R2013':'AC1027','R2018':'AC1032'}[version]
    c,=[e for e in a['rows'] if e['kind']=='CIRCLE' and e['radius']==6]
    measured,=[e for e in a['rows'] if e['kind']=='CIRCLE' and e['radius']==5]
    title,=[e for e in a['rows'] if e.get('value')=='复核 A']
    changes=[dict(id=c['id'],kind='CIRCLE',set={'radius':8}),
             dict(id=title['id'],kind='TEXT',set={'value':'复核 B'})]
    result=f.with_name(version+'-copy.dwg')
    proof=edit_native(f,result,source_hash=a['source'],edits=changes)
    b=inspect_native(result)
    assert proof['result']==b['source'] and proof['untouched']==a['records']-2
    for field in ('layouts','records','links','units','version'): assert a[field]==b[field]
    expected={e['id']:e for e in a['rows']}
    for item in changes:expected[item['id']].update(item['set'])
    assert expected=={e['id']:e for e in b['rows']}
    def blocked(out,plan,digest,error):
        try:edit_native(f,out,source_hash=digest,edits=plan)
        except error:pass
        else:raise AssertionError('unsafe update accepted')
    tmp=folder/'bad.dwg'
    blocked(result,changes,a['source'],FileExistsError)
    blocked(tmp,changes,b['source'],ValueError)
    blocked(tmp,changes+changes,a['source'],RuntimeError)
    # A radius change alone would leave the diameter dimension pointing to the old circle.
    blocked(tmp,[dict(id=measured['id'],kind='CIRCLE',set={'radius':7})],a['source'],RuntimeError)
    blocked(tmp,[dict(changes[0],set={'radius':-1})],a['source'],RuntimeError)
    assert f.read_bytes()==before and not tmp.exists() and inspect_native(result)['source']==b['source']
    print(version,'OK')

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as root:
        for v in ('R2010','R2013','R2018'):run(Path(root),v)
