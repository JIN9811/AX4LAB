"""Export bed datums from the same parameters used to build the printer mesh."""
import json
from pathlib import Path


def export_bed_kinematics(parameters, destinations):
    dimensions = {key: entry['value'] for key, entry in parameters['dimensions'].items()}
    source_y = dimensions['bed_center_y_mm']
    assembly_y = dimensions.get('bed_assembly_y_offset_mm', 0.)
    contract = {
        'schema': 'ax4lab.printer-kinematics.v1',
        'frame': 'printer_body',
        'bed_center_y_m': (source_y + assembly_y) / 1000.,
        'bed_zero_surface_height_mm': dimensions['main_nozzle_height_mm'],
        'bed_size_m': dimensions['main_print_volume_mm'][0] / 1000.,
        'source_bed_center_y_mm': source_y,
        'bed_assembly_y_offset_mm': assembly_y,
        'packed_bed_down_mm': 260.,
        'note': 'Bed center in printer-body coordinates; already baked into the packed bed mesh. Do not add this Y offset to its ROS frame.',
    }
    for destination in destinations:
        path = Path(destination)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(contract, indent=2) + '\n')
    return contract
