"""Inert wire observations for the pinned virtual instrument. No scheduler or device tools."""
from hashlib import sha256
from pathlib import Path
import re


class SensorFrames:
    def __init__(self, root, identity, session_id):
        self.root = Path(root)/"synthetic-instrument"
        self.identity = identity
        self.session = session_id
        self.file = None
        self.events = []

    def receive(self, bridge, payload, result):
        assert payload["runtime_mode"] == "test" and result["mode"] == "simulator"
        assert payload["virtual_bridge_simulation"] is True
        assert payload["run_id"] == self.identity["run_id"] and payload["specimen_id"] == self.identity["specimen_id"]
        assert payload["loop_id"] == self.identity["loop_count"] and payload.get("workflow_execution_id")
        skill = payload["equipment_skill_id"]
        actions = {row["action"] for row in bridge.config.registered_programs[payload["program_id"]]["sequence"]}
        if not result["ok"]:
            return result
        if skill == "utm_save_raw_data":
            assert "wait_for_file" in actions and self.file is None
            export = payload["export_context"]
            assert export == {"mode":"test","session_id":self.session,"specimen_id":self.identity["specimen_id"],
                              "loop_index":payload["loop_id"]+1,"repeat_index":1}
            assert all(re.fullmatch(r"[A-Za-z0-9_-]+",export[k]) for k in ("session_id","specimen_id"))
            self.root.mkdir(exist_ok=False)
            session, specimen = (re.sub(r"[_-]+","-",export[k]) for k in ("session_id","specimen_id"))
            self.file = self.root/f"test_{session}_{specimen}_loop-{export['loop_index']:04d}_rep-0001.csv"
            # Three synthetic sensor frames span the reviewed interval, 1 J of loading work.
            self.file.write_bytes(b"Time,Load,Disp,Table\r\nsec,N,mm,mm\r\n0,0,0,0\r\n1,100,5,5\r\n2,200,10,10\r\n")
        if skill in {"utm_save_raw_data","utm_validate_raw_data"}:
            assert self.file and "wait_for_file" in actions
            data = self.file.read_bytes()
            probe = bridge._probe_utm_csv_bytes(data)
            assert probe["ok"], probe
            artifact = {"kind":"utm_csv","artifact_id":f"sensor-{skill}","windows_path":"C:/fixture/"+self.file.name,
                        "local_path":str(self.file),"linux_path":str(self.file),"sha256":sha256(data).hexdigest(),
                        "pulled_to_linux":True,"local_parse_ok":True,"stable_for_sec":2,"synthetic":True,
                        "row_count_probe":probe["row_count_probe"],"columns_probe":probe["columns_probe"]}
            self.events.append({"skill":skill,"sha256":artifact["sha256"],"file":self.file.name})
            return {**result,"synthetic":True,"actuation_performed":False,"output_artifacts":[artifact],
                    "result_file":str(self.file),"utm_csv_path":str(self.file),
                    "data_integrity":artifact,"data_acquisition":{**artifact,"status":"pulled_to_linux"}}
        if skill == "utm_restore_robot_clearance":
            # Explicit simulator readings; the fixture does not perform image recognition or attest to real clearance.
            assert "wait_until_image" in actions and "screenshot" in actions and self.file
            assert payload["runtime_values"]["robot_entry_clearance_mm"] == "150"
            from PIL import Image, ImageDraw
            image = Image.new("RGB",(192,40),"white")
            ImageDraw.Draw(image).text((2,2),"VIRTUAL 150 mm",fill="black")
            file = self.root/"virtual-clearance.png"
            image.save(file)
            origin = "C:/fixture/"+file.name
            trace = [{"step":f"FIXTURE_{i}_WAIT_UNTIL_IMAGE","status":"ok","detail":name+" via image"}
                     for i,name in enumerate(("target_inter_jig_distance_150_mm","entry_height_150_mm","next_test_ready_loaded"))]
            trace.append({"step":"SCREENSHOT_ROBOT_CLEARANCE_RESTORED","status":"ok","detail":origin})
            self.events.append({"skill":skill,"sha256":sha256(file.read_bytes()).hexdigest(),"file":file.name})
            return {**result,"step_trace":[*result["step_trace"],*trace],"synthetic":True,"actuation_performed":False,
                    "output_artifacts":[{"kind":"screen_png","windows_path":origin,"local_path":str(file),
                                         "pulled_to_linux":True,"synthetic":True}]}
        return result
