/* Bridge-side integration only. The recorder, player and labels share the task UI build. */
const physicalSkills = (() => {
  let catalog, mounting, render, nextSelection;
  const panel = document.getElementById("physical-skills-tab");
  const query = new URLSearchParams(location.search);
  if (query.get("skill_task") || query.has("skill_project")) nextSelection = {
    id: query.get("skill_task") || "", revision: Number(query.get("skill_revision")) || null,
    project: query.get("skill_project"),
  };

  function remember({id,revision,project}) {
    const url = new URL(location.href);
    for (const [name,value] of Object.entries({skill_task:id || null, skill_revision:revision, skill_project:project})) {
      if (value == null) url.searchParams.delete(name);
      else url.searchParams.set(name,value);
    }
    history.replaceState(history.state, "", url);
  }

  async function read(url) {
    const response = await fetch(url, {cache:"no-store", headers:{"X-AX4LAB-Target":"physical"}});
    if (!response.ok) throw new Error("MTC recording unavailable. Check the task console.");
    return response.json();
  }

  function capabilities() {
    if (!catalog) {
      const path = document.getElementById("manipulation-operations-tab").dataset.capabilitiesEndpoint;
      catalog = read(path).catch(error => {catalog = null; throw error;});
    }
    return catalog;
  }

  function dataset(take) {
    if (take.repo_id) {
      const title = [take.project_name, take.split, take.total_episodes +
        (take.total_episodes === 1 ? " episode" : " episodes"), take.cameras.join(" + ")].join(" · ");
      return {
        ...take, title, physical_skill:true, profile_id:"rebot_b601_rs", codebase_version:"v3.0",
        instruction:take.project_name, sidecars:["Physical Skills",take.project_name,take.split],
      };
    }
    const split = take.metadata.split;
    const repo = "skills-" + split + "/" + take.id + "-r" + take.label_revision;
    return {
      repo_id:repo, path:take.package + "/lerobot", physical_skill:true, split,
      profile_id:"rebot_b601_rs", instruction:take.metadata.instruction,
      total_frames:take.training_frames ?? take.frames, total_episodes:1, codebase_version:"v3.0",
      sidecars:["Physical Skills", take.metadata.seed_id || split],
      title:[take.metadata.seed_id, take.task_id, split, "r" + take.label_revision, take.id.slice(0,8)].filter(Boolean).join(" · "),
    };
  }

  async function sources() {
    const {endpoints} = await capabilities();
    const data = await read(endpoints.skills);
    if (!data.takes) throw new Error(data.message || "Recorder unavailable.");
    return [
      ...(data.datasets || []).filter(d => d.ready),
      ...data.takes.filter(t => t.package && !t.dataset_id),
    ].map(dataset);
  }

  let inView = false;
  function visible() { return inView && !document.hidden; }

  async function update() {
    if (!render && !visible()) return;
    if (!render) {
      if (mounting) return;
      mounting = true;
      try {
        const {api,endpoints,workspaces} = await capabilities();
        const editorUrl = workspaces.find(w=>w.id==="tasks")?.url;
        if (!api || !editorUrl || !endpoints.skills_ui) throw new Error("Missing skills entry");
        const module = await import(endpoints.skills_ui);
        render = module.mount(panel, {
          apiBase:api, editorUrl, remember,
          episodeCount() {
            const input = document.getElementById("lerobot-episodes-input");
            if (input?.dataset.userEdited && input.validity.valid) return Number(input.value);
          },
          summary(state, count, datasets) {
            document.querySelector('a[href="#physical-skills-tab"]').title =
              state[0].toUpperCase() + state.slice(1) + " · " + count + (count===1?" take":" takes");
            if (state === "idle" && datasets && skillTrainingSource?.project_id) {
              const source = datasets.find(d => d.repo_id === skillTrainingSource.repo_id && d.ready);
              if (source?.path !== skillTrainingSource.path)
                usePhysicalDataset("prepare", source ? dataset(source) : null);
            }
          },
          handoff(action, take) { usePhysicalDataset(action, dataset(take)); },
        });
      } catch {
        catalog = null;
        const hint = panel.querySelector("[role=status]");
        hint.textContent = "MTC recording could not load. Check the installed task UI. ";
        const retry = document.createElement("button");
        retry.className = "btn"; retry.textContent = "Retry";
        retry.onclick = update;
        hint.appendChild(retry);
        return;
      } finally { mounting = false; }
    }
    render(visible(), nextSelection);
    nextSelection = null;
  }
  // Keep edits mounted and suspend status/preview requests outside the recorder.
  new IntersectionObserver(entries => {
    inView = entries[entries.length - 1].isIntersecting;
    update();
  }).observe(panel);
  document.addEventListener("visibilitychange", update);
  const fromSaved = document.querySelector("[data-task-record]");
  fromSaved.addEventListener("click", () => {
    nextSelection = {id:fromSaved.dataset.task, revision:Number(fromSaved.dataset.revision)};
    remember(nextSelection);
    location.hash = panel.id;
  });
  return {sources};
})();
