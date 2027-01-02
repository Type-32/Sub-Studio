import subprocess
import unittest
from pathlib import Path

from tests.js_runtime import NODE


class WireGridTests(unittest.TestCase):
    def check(self, script):
        source = """
            import {strict as assert} from 'node:assert'
            import {wireStep,wireOrigin,wirePointAt} from './web/wire-grid.js'
            const view = {
              zoom: 1, step: 16, order: [], hidden: new Set(),
              visible: e => !view.hidden.has(e.layer),
              prefabs: {door:{door:{horizontal:false}}, hatch:{door:{horizontal:true}}}
            }
            const wire = (id,...nodes) => ({id,wire:true,nodes})
            const snap = (x,y,opts) => wirePointAt(view,[x,y],opts)
            const point = (x,y,opts) => snap(x,y,opts).point
        """
        subprocess.run(
            [NODE, "--input-type=module", "-e", source + script],
            check=True,
            cwd=Path(__file__).resolve().parents[1],
        )

    def test_half_grid_and_ship_offsets(self):
        self.check("""
            assert.equal(wireStep(view),8)
            assert.deepEqual(wireOrigin(view),[0,0])
            assert.deepEqual(point(88,-120),[88,-120])
            assert.deepEqual(point(4,-4),[8,-8])
            assert.deepEqual(point(12,-12),[8,-8])
            view.scene={wireGrid:[0,7]}
            assert.deepEqual(point(-1241,615.2,{settings:{wires:false}}),[-1240,615])
            view.scene.wireGrid=[0,6]
            assert.deepEqual(point(487,-185),[488,-186])
            view.step=4
            assert.deepEqual(point(487,-185),[488,-186])
            assert.equal(wireStep(view),4)
            view.wireStep=1
            assert.deepEqual(point(487,-185),[487,-185])
        """)

    def test_mixed_wire_offsets_and_crossing_segments(self):
        self.check("""
            view.scene={wireGrid:[0,2]}
            view.order=[wire(454,[696,48],[1783.9961,48]),wire(1104,[672,43],[192,43]),
                        wire(1087,[-344,569.999],[-496,569.999]),wire(10,[-390.5,525],[-390.5,602])]
            assert.deepEqual(point(706,49),[704,48])
            assert.deepEqual(point(567,44),[568,43])
            assert.deepEqual(point(722,49,{ignore:454}),[720,50])
            assert.deepEqual(point(-432,571),[-432,569.999])
            const cross=snap(-389,570)
            assert.deepEqual(cross.point,[-390.5,569.999])
            assert.deepEqual(cross.guides.map(l=>l.id).sort((a,b)=>a-b),[10,1087])
            assert.deepEqual(point(-531,571),[-528,570])
            assert.deepEqual(point(-432,571,{settings:{wires:false}}),[-432,570])
            assert.deepEqual(point(-432.1234,571,{active:false}),[-432.12,571])
        """)

    def test_door_and_hatch_axes(self):
        self.check("""
            view.order = [{id:7,key:'door',rect:[1184,248,24,208]},
                          {id:48,key:'hatch',rect:[144,152,128,49]}]
            const door=snap(1195,165)
            assert.deepEqual(door.point,[1196,168])
            assert.deepEqual(door.guides,[{kind:'door',from:[1196,248],to:[1196,40],id:7}])
            assert.deepEqual(point(1195,483),[1192,480])
            assert.deepEqual(point(209,126),[208,127.5])
            assert.deepEqual(point(209,126,{settings:{grid:false}}),[209,127.5])
            view.order=[...view.order,wire(14,[1196,240],[1179.5,257])]
            assert.deepEqual(point(1180,256),[1179.5,257])
        """)

    def test_neighbor_alignment_and_axis_lock(self):
        self.check("""
            const previous=[-25.5,42], next=[98,86.25]
            assert.deepEqual(point(-24,87,{previous,next}),[-25.5,86.25])
            assert.deepEqual(point(-24,87,{previous,next,settings:{wires:false}}),[-24,88])
            assert.deepEqual(point(14,62,{previous,straight:true}),[16,42])
            assert.deepEqual(point(-17,-13,{previous,straight:true}),[-25.5,-16])
            assert.deepEqual(point(-17,-13,{previous,straight:true,active:false}),[-25.5,-13])
            assert.deepEqual(point(-17,-13,{previous,straight:true,settings:{grid:false,wires:false}}),[-25.5,-13])
            assert.deepEqual(previous,[-25.5,42])
            assert.deepEqual(next,[98,86.25])
        """)

    def test_diagonals_and_nearest_endpoint(self):
        self.check("""
            view.order=[wire(24,[0,0],[80,60]), wire(25,[90,10],[98,10])]
            const hit=snap(21,16)
            assert.equal(hit.guides[0].id,24)
            assert.ok(Math.abs(hit.point[0]*.75-hit.point[1]) < 1e-8)
            assert.deepEqual(point(39,32,{previous:[40,7],straight:true}),[40,30])
            assert.deepEqual(point(21,16,{ignore:24}),[24,16])
            assert.deepEqual(point(1,1),[0,0])
            assert.deepEqual(point(95,9),[98,10])
            view.order=[wire(26,[90.5,46])]
            assert.deepEqual(point(89,44),[90.5,46])
            view.order=[wire(731,[968,102],[904,101]),wire(732,[968,102],[840,101])]
            assert.deepEqual(point(904,101.5),[904,101.5])
            view.order=[wire(886,[-504,-460],[-408,-484]),wire(911,[-456,-404],[-456,-604])]
            assert.deepEqual(point(-456,-472),[-456,-472])
        """)

    def test_zoom_visibility_and_index_lifetime(self):
        self.check("""
            const target={...wire(1168,[584,-248],[584,-592]),layer:'main'}
            const inactive=[{parent:1},{disabled:true}].map((flags,i)=>({...wire(i,[589,-300],[589,-510]),...flags}))
            let visits=0
            const others=Array.from({length:4000},(_,i)=>wire(3000+i,[i,800],[i+7,840]))
            view.visible=e=>{visits++; return !view.hidden.has(e.layer)}
            view.order=[...others,...inactive,target]
            assert.deepEqual(point(589,-348),[584,-344])
            assert.ok(visits<100)
            view.zoom=2
            assert.deepEqual(point(589,-348),[592,-344])
            assert.deepEqual(point(589,-348,{settings:{tolerance:11}}),[584,-344])
            view.zoom=1
            view.hidden.add('main')
            assert.deepEqual(point(589,-348),[592,-344])
            view.hidden.clear()
            assert.equal(snap(586,-347).guides[0].id,1168)
            view.order=[wire(68,[587,-300],[587,-500])]
            assert.equal(snap(586,-347).guides[0].id,68)
        """)
