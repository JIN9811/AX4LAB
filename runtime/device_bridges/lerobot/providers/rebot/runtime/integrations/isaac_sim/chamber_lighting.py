"""Emit light from the two existing upper-side X2D LED diffusers."""
import json
import numpy as np


def install(stage, assets, snapshot):
    from pxr import Gf, Sdf, UsdGeom, UsdLux, UsdShade

    parts = json.loads((assets / 'exports/assets/printer/index.json').read_text())['parts']
    index = next(i for i, p in enumerate(parts) if p['name'] == 'interior_chamber_led')
    installed = []
    for entity in snapshot['entities']:
        if entity['asset'] != 'printer':
            continue
        root = '/World/' + entity['id']
        diffuser = UsdGeom.Mesh(stage.GetPrimAtPath(f'{root}/parts/parts_{index:04d}'))
        points = np.asarray(diffuser.GetPointsAttr().Get())
        material = UsdShade.Material.Define(stage, root + '/ChamberLEDMaterial')
        shader = UsdShade.Shader.Define(stage, root + '/ChamberLEDMaterial/Surface')
        shader.CreateIdAttr('UsdPreviewSurface')
        shader.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.95, .94, .86))
        shader.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(5., 4.75, 4.3))
        material.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), 'surface')
        UsdShade.MaterialBindingAPI.Apply(diffuser.GetPrim()).Bind(material)
        for side, selection in (('Left', points[:, 0] < 0), ('Right', points[:, 0] > 0)):
            group = points[selection]
            low, high = group.min(axis=0), group.max(axis=0)
            center = (low + high) / 2
            # The default RectLight emits along local -Z, toward the heatbed.
            # Put it just below the diffuser so its own housing cannot occlude it.
            center[2] = low[2] - .0005
            light = UsdLux.RectLight.Define(stage, root + '/ChamberLED' + side)
            light.CreateWidthAttr(float(high[0] - low[0]))
            light.CreateHeightAttr(float(high[1] - low[1]))
            light.CreateNormalizeAttr(False)
            light.CreateIntensityAttr(12000.)
            light.CreateColorAttr(Gf.Vec3f(1., .95, .86))
            UsdGeom.Xformable(light.GetPrim()).MakeMatrixXform().Set(
                Gf.Matrix4d().SetTranslate(Gf.Vec3d(*map(float, center))))
            installed.append(str(light.GetPath()))
    return installed
