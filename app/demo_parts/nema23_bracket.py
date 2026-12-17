t = 6          # plate thickness
w = 70         # bracket width
base_l = 80    # base plate length
wall_h = 75    # motor wall height
bolt = 47.14   # NEMA23 bolt square
base = cq.Workplane("XY").box(base_l, w, t).translate((0, 0, t / 2))
wall = cq.Workplane("XY").box(t, w, wall_h).translate((-base_l / 2 + t / 2, 0, wall_h / 2))
body = base.union(wall)
# motor face: centre bore for the pilot + 4 bolt holes
body = (body.faces("<X").workplane(centerOption="CenterOfBoundBox").hole(38.2)
        .faces("<X").workplane(centerOption="CenterOfBoundBox")
        .rect(bolt, bolt, forConstruction=True).vertices().hole(5.2))
# base mounting holes
body = body.faces(">Z").workplane().center(8, 0).rect(50, 44, forConstruction=True).vertices().hole(6.5)
gusset = (cq.Workplane("XZ").polyline([(-base_l / 2 + t, t), (-base_l / 2 + t + 30, t), (-base_l / 2 + t, t + 30)])
          .close().extrude(t / 2, both=True))
result = body.union(gusset.translate((0, w / 2 - t, 0))).union(gusset.translate((0, -w / 2 + t, 0)))
