"""Publish immutable LeRobot datasets from a project's current episode revisions."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


def collections(root, takes, names, exporting=None):
    """Use the full recorder catalog, independent of the recent-takes UI limit."""
    groups = {}
    for take in sorted(takes, key=lambda t: t.get('episode_number', 0)):
        if take['state'] != 'review' or not (take.get('package') or take['id'] == exporting):
            continue
        project = take['project_id']
        split = take['metadata'].get('split', 'train')
        # Partial camera selections have different feature schemas. Keep them
        # usable without filling in missing observations or mixing holdouts.
        schema = (take.get('fps'), take.get('camera_shapes', take['metadata'].get('cameras', [])))
        key = hashlib.sha256(json.dumps([project, schema], sort_keys=True).encode()).hexdigest()[:16]
        repo = f'skills-{split}/project-{key}'
        take['dataset_id'] = repo
        group = groups.setdefault(repo, dict(
            repo_id=repo, project_id=project, split=split, project_name=names.get(project,project),
            cameras=take['metadata'].get('cameras',[]), total_frames=0, sources=[]))
        group['sources'].append([take['id'], take['label_revision']])
        group['total_frames'] += take.get('training_frames', take.get('frames')) or 0
    for group in groups.values():
        version = hashlib.sha256(json.dumps(group['sources']).encode()).hexdigest()[:24]
        target = root/'datasets'/group['repo_id']/version
        group.update(path=str(target), total_episodes=len(group['sources']),
                     ready=(target/'meta/info.json').is_file())
    return list(groups.values())


def link_video(source, dest):
    # Each source video is already finalized. Never append or transcode it.
    try:
        os.link(source, dest)
    except OSError:
        shutil.copyfile(source, dest)
    return str(dest)


def build(root, group):
    from lerobot.datasets import aggregate
    from utils import lerobot_dataset_manager as manager
    from utils.lerobot_dataset_v3 import verify
    target = Path(group['path'])
    if (target/'meta/info.json').is_file():
        return
    paths = [root/ident/f'r{rev}'/'lerobot' for ident,rev in group['sources']]
    target.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        stage = Path(temp)/'dataset'
        # This isolated export worker uses LeRobot's own remapping for tasks,
        # timestamps, video indices and statistics. Only the mp4 copy changes.
        original = aggregate.shutil
        try:
            from types import SimpleNamespace
            aggregate.shutil = SimpleNamespace(copy=link_video)
            aggregate.aggregate_datasets([item[0] for item in group['sources']], group['repo_id'],
                                         roots=paths, aggr_root=stage,
                                         concatenate_videos=False, concatenate_data=False)
        finally:
            aggregate.shutil = original
        mappings, reports, warnings = [], [], []
        for index, source in enumerate(paths):
            src = manager._load_source_dataset(root, {'dataset_path':str(source)})
            mappings.append(manager.EpisodeMapping(src, 0, index, src.info['total_frames']))
            report = json.loads((source/'meta/physical_skill.json').read_text())
            reports.append(dict(report, episode_index=index))
        manager._copy_sidecars(mappings,stage,target,warnings)
        media = json.loads((paths[0]/'meta/vr_media.json').read_text())
        media.pop('parent_run_id',None)
        media.update(parent_run_ids=[item[0] for item in group['sources']], split=group['split'])
        (stage/'meta/vr_media.json').write_text(json.dumps(media,indent=2))
        (stage/'meta/physical_skills.json').write_text(json.dumps(dict(
            project_id=group['project_id'], split=group['split'], episodes=reports),ensure_ascii=False))
        info = json.loads((stage/'meta/info.json').read_text())
        check = verify(stage,info)
        if warnings or not check['ok'] or any(info[k] != group[k] for k in ('total_episodes','total_frames')):
            raise ValueError(f"Episode merge failed: {warnings or check['errors'] or 'count mismatch'}")
        stage.rename(target)


def main():
    # Run encoding and aggregation in the same LeRobot process. The recorder
    # service does not load the ML runtime or wait for it on its socket thread.
    job = json.load(sys.stdin)
    root = Path(job['root'])
    if job.get('export'):
        from skill_export import export
        ident, revision = job['export']
        folder = root/ident
        output = folder/f'r{revision}'
        if not (output/'lerobot/meta/info.json').is_file():
            export(folder,output)
    for group in job['datasets']:
        build(root,group)


if __name__ == '__main__':
    main()
