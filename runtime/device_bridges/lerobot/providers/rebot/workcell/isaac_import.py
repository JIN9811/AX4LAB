"""Native Isaac 6.2 URDF importer, run on demand with Isaac's python.sh."""
import os,sys,json,xml.etree.ElementTree as E
from pathlib import Path
ROOT=Path(__file__).resolve().parent
out=ROOT/'exports/isaac';out.mkdir(exist_ok=True)
r=E.parse(ROOT/'exports/workcell.urdf').getroot()
for name in ('utm','desk','printer_left','printer_right','scale','foamboard'):
 for tag,attr,val in [('link','name',name),('joint','name',name+'_mount')]:
  node=r.find(f"{tag}[@{attr}='{val}']")
  if node is not None:r.remove(node)
for m in r.findall('.//mesh'):m.set('filename',str((ROOT/'exports'/m.get('filename')).resolve()))
E.ElementTree(r).write(out/'robot.urdf',encoding='utf-8',xml_declaration=True)
from isaacsim import SimulationApp
app=SimulationApp({'headless':True,'width':640,'height':480,'anti_aliasing':0})
try:
 import omni.kit.app
 manager=omni.kit.app.get_app().get_extension_manager()
 for name in ['omni.scene.optimizer.core','isaacsim.robot.schema','isaacsim.asset.importer.urdf']:manager.set_extension_enabled_immediate(name,True)
 from isaacsim.asset.importer.urdf.impl import URDFImporter,URDFImporterConfig
 cfg=URDFImporterConfig(urdf_path=str(out/'robot.urdf'),usd_path=str(out/'robot'),fix_base=True,merge_fixed_joints=False,run_asset_transformer=False,run_multi_physics_conversion=False,collision_from_visuals=False)
 path=URDFImporter(cfg).import_urdf()
 from pxr import Usd
 binary=Path(path).with_suffix('.usdc');stage=Usd.Stage.Open(str(path));stage.GetRootLayer().Export(str(binary));stage=None
 if Path(path)!=binary:Path(path).unlink()
 (out/'import-result.json').write_text(json.dumps({'robot_usd':str(binary.relative_to(ROOT)),'success':bool(path)}))
 print('AX4LAB_IMPORT_RESULT',path,flush=True)
finally:app.close()
