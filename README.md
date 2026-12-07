# vm-dashboard

A small web app that shows the health of the VMs and Kubernetes clusters we run, without opening a
Kubernetes desktop client. It reads ordinary kubeconfig files and runs a read-only check every
15 minutes. The one thing it can change on a cluster is deleting pods (finished ones in bulk, one chosen pod, or
every pod of a namespace), when you ask it to.

- **Main page:** cluster health in one strip (click a status to filter), then every cluster in a table (click a
  column header to sort; by default problems come first): status, CPU/memory, its **Software Version** and **Language Pack Version** (the same `key_versions` as the VM
  page), services, pods, its issues in short (*Disk pressure*, *Unhealthy services*, *Other unhealthy
  services*, *Evicted pods*; the details are on its page) and, in a column of their own, its **suggestions**
  (💡 and how many). Services on a different version from most other VMs are not listed as issues and don't
  put a VM under *Needs attention*, since that is often intended: the VM page lists them (folded away), with
  which VMs run which version. When there is no majority (for example 2 VMs on 2 versions) nothing is listed,
  since no VM is the odd one out. The app follows the system light/dark theme or one you pick.
- **Workloads without pods:** a workload that has no pods at all is not listed, not counted among the VM's
  services and does not affect the VM's status (OpenLens shows no pod for it either). That covers workloads
  scaled to 0 (`kubectl scale --replicas=0`), DaemonSets that fit no node, CronJobs with no runs left, and
  workloads that cannot create their pods (e.g. refused by an admission policy).
- **VM page:**
  - **The VM in one row:** its pods by status, its **Software Version** and **Language Pack Version** (the versions
    of `automation-system-management` and `static-content-server`, set by `key_versions`; in amber, with what
    most VMs run under it, when most VMs run another one), CPU/memory usage and ephemeral storage. A node problem
    (NotReady, memory/disk/PID pressure, cordoned, high CPU/memory) shows in the VM's status at the top.
  - **Services:** one row per Deployment, StatefulSet, DaemonSet or CronJob, with the columns OpenLens shows
    for pods: its status (**Running**, **Not ready**, **Pending**, **Failed**, **Unavailable** when it is down
    though none of its pods fails, e.g. its only pod is not ready, **Evicted**, or **Completed** for a finished
    job run; the colour always matches the word, and the detail such as CrashLoopBackOff is in the Notes and
    the tooltip), its **version**, ready replicas, one square per **container** (grouped by pod; an evicted
    pod is a dashed purple square), restarts and age. Click a row for its pods. Click a column header to sort
    by it (as on the main page); by default problems come first. A version is flagged when it
    differs from most VMs, or when the service's pods run different versions (for example a rollout that is
    stuck). **Only problems** does not list a service just because its version differs from most VMs. A Deployment whose rollout stopped making progress (`ProgressDeadlineExceeded`) or that cannot
    create pods (`ReplicaFailure`, e.g. a quota) is flagged with what its conditions say; its open row lists
    the conditions that are true (Available, Progressing), as OpenLens' Conditions column does. A CronJob shows
    its schedule, and its open row whether it is **suspended**, its last run and how many jobs run now.
  - **Pods** (a service's open row, and the pod details) show their status in the words `kubectl get pods`
    uses: Running, CrashLoopBackOff, ImagePullBackOff, ContainerCreating, Init:0/1, Error, Completed,
    Terminating, Evicted... A running pod that is not ready shows **NotReady**, so a green "Running" is always
    a healthy pod. (OpenLens shows the pod's phase instead, so a crashing pod reads "Running" there.)
    **Restarts** count the main containers only, as kubectl and OpenLens do.
  - **Events:** every event Kubernetes still holds (it keeps them for about an hour), newest first, each with
    its age. One dropdown filters by type: **Normal**, **Warning**, **Critical** (a warning whose reason means
    something broke, such as BackOff, Failed, FailedScheduling, OOMKilling, Evicted or NodeNotReady) or all;
    another by namespace, listing every namespace of the cluster.
  - **Recent changes** (for example "pod X evicted at 14:15"). Click a change to open that pod's details.
  - Each service shows whether the VM **pulled the image** and the digest it pulled (in its Notes when a pull
    failed or the build differs from most VMs); click a pod for its image, digest and pull status.
  - Click a pod for details: its version, image, pulled digest, pull status and policy, reason, message,
    containers, restarts, **QoS class**, its **conditions** (PodScheduled, Initialized, ContainersReady,
    Ready) and **its own events**.
  - **Pod logs**, as OpenLens' Logs tab: the 📜 button at the end of a pod row (or **Logs** in the pod's details)
    opens them in a panel at the bottom of the page (drag its top edge to resize). It shows the last 500 lines
    of one container (pick it, init containers too), 500 more each time you scroll to the top, and new lines
    every 5 seconds while it runs; **Newest** jumps back down. **Timestamps** shows the time Kubernetes stored
    with each line (in your time zone), **Previous container** the run before the last restart (what a
    crashing container printed), **Wrap** wraps long lines. Search (Ctrl+F; Enter / Shift+Enter for the
    next / previous match) marks every match. **Download** saves the lines shown or the whole log (up to 20 MiB).
    A container that has not started has no logs yet: the panel shows what Kubernetes says. With `--demo` the
    lines are made up.
- **What to do:** for each problem, the app suggests a fix, with commands ready to paste
  (see [Recommendations](#recommendations)).
- **Settings page** (⚙ top right): theme, plus the `config.yaml` options as simple choices: check interval,
  history length, warning thresholds, timeouts, namespaces to hide and VM display names. Changes apply right
  away (no restart) and are written into `config.yaml`, keeping its comments. Kubeconfig paths and
  `extra_path` are shown but can only be changed in the file, because they decide which login programs run.
- **Add VM:** a page of its own (and the first page while there are no VMs): connect to Navify with an API
  token, pick VMs from its list of edge clusters, or upload or paste a kubeconfig. When the app is opened in
  a new tab, a short opening (about 1.4 s, click to skip) shows once; it is left out when the system asks for
  less motion.
- **Remove VM:** on a VM's page, **Remove VM** deletes its kubeconfig from `kubeconfigs/` and its history.
  On the main page, tick one or more clusters (the rows are numbered) and press **Remove**; the confirmation
  names every cluster that goes, including others from the same kubeconfig file. Clusters from a kubeconfig
  listed in `config.yaml` cannot be ticked: remove them there.
  Kubeconfigs from `~/.kube/config` or listed in `config.yaml` are never deleted by the app.
- **Delete finished pods:** as in OpenLens, a VM page can delete pods that have stopped for good, in bulk.
  There are three kinds: **Evicted** (the node evicted them), **Succeeded** (they ran to the end, such as a
  Job's pods, shown as Completed) and **Failed** (they ended with an error). Tick the kinds to delete; each
  checkbox shows how many such pods there are. **Delete N pods** above the services deletes them on the whole VM
  (all namespaces). A service's expanded pod list has the same checkboxes and button for just that service. The
  ticked kinds are shared by the VM and its services, and remembered in the browser (all three at first).
  A short "Are you sure?" comes first. Pods are removed the way OpenLens removes them, with an Eviction request;
  for a pod that has already stopped, Kubernetes simply deletes it. Each pod is read again just before and
  removed only if it has still finished as one of the ticked kinds (the request carries its uid), so running
  pods are never touched. The VM is checked again right after, and the page says what was
  deleted and what was not (for example when your kubeconfig's user may not evict pods). With `--demo` nothing is really deleted: the pods
  are hidden until the app restarts. Turn it off with `allow_deleting_evicted_pods: false`.
- **Delete a pod or a namespace's pods:** in a service's open row, the 🗑 at the end of each pod row deletes
  that pod, whatever its state. With a namespace chosen above the services, **Delete all N pods in
  *namespace*** deletes every pod of that namespace on this VM, running ones too (pods on other VMs of the
  same cluster are not touched). This is a restart: pods of a Deployment, StatefulSet, DaemonSet or Job are
  started again by it, while a pod that nothing manages is gone for good; the "Are you sure?" says which. The
  namespace itself and everything else in it stay. They are removed with an Eviction too, so a
  PodDisruptionBudget can refuse a running pod (the page says so). Same setting as above.
- **History:** every check is kept in SQLite (`data/dashboard.db`) for 7 days; each VM page's recent changes
  come from it.

It runs locally and listens on `127.0.0.1` only. Kubeconfig contents never leave the backend.

## Requirements

- Python 3.10+ and Node.js 18+ (Node is only needed to build the UI)
- Network access from this machine to each cluster's API server
- **Any auth plugin your kubeconfigs use.** If a kubeconfig's `users:` entry has an `exec:` block
  (for example `command: kubectl` with `args: [oidc-login, ...]`), that program must be installed and
  on PATH. For `kubectl oidc-login` you need both:
  - `kubectl` (https://kubernetes.io/docs/tasks/tools/)
  - the kubelogin plugin (`kubectl krew install oidc-login`, or download `kubectl-oidc_login` from
    https://github.com/int128/kubelogin/releases and put it on PATH)

  On a Mac, Homebrew installs both: `brew install kubectl kubelogin`.

  If they live somewhere that is not on PATH, list that folder under `extra_path:` in `config.yaml`.
  If a plugin is missing or fails, the VM shows as *Unreachable* with "Auth plugin problem" and the
  plugin's own error message, for example "kubectl plugin 'oidc-login' is not installed".

  How login plugins run:
  - The plugin's error output is always captured, and it never prompts in the console window.
  - VMs that share a login share one token, reused until it expires. So `kubectl oidc-login` asks you to
    log in in the browser once, not once per VM. One login program runs at a time, but a VM whose token is still
    valid never waits for one (for example while the Navify sign-in waits for you in the browser).
  - A login that hangs is stopped after `auth_plugin_timeout_seconds` (default 120).
  - kubelogin's browser login listens on port 8000 by default, which this app also uses. kubelogin then
    falls back to port 18000. If your identity provider only allows `localhost:8000` as a redirect, run
    the app on another port: `start.bat --port 8080` (Mac: `./start.command --port 8080`).

## Quick start (Windows)

1. Double-click `start.bat`, or run it from a terminal. The first run creates the Python
   environment and builds the UI. When a `git pull` changes the UI, the next start rebuilds it by itself.
2. Open http://127.0.0.1:8000.
3. The first time, the app opens on **Welcome to VM Dashboard** (later: **+ Add VM**). Paste a Navify API
   token and click **Connect**, tick the VMs you want and click **Add**. Or, under **Have a kubeconfig?**,
   upload a kubeconfig file or paste its text. The app saves each kubeconfig and checks those VMs right away.

The first check runs at startup. After that it runs every 15 minutes, or whenever you press
**Check all VMs now** / **Check this VM now**.

**Just looking?** Double-click `start-demo.bat` (or run `start.bat --demo`). It shows a simulated fleet
of 12 VMs shaped after checks of a real one (made-up names, addresses and registry): single-node Talos
clusters with the same platform and about 100 services each, some with the problems seen there (disk
pressure with ~100 evicted pods, a crashing Keycloak, pods that cannot be scheduled, a VM that answers 403,
one on the previous release, a stuck rollout), with 24 hours of history. It needs no clusters, and adding
VMs is turned off in demo mode.

## Quick start (macOS)

1. Install Python 3.10+ and Node.js if you don't have them: `brew install python node` (the `python3` that
   comes with macOS is usually too old).
2. Double-click `start.command` in Finder, or run `./start.command` in Terminal. The first run creates the
   Python environment and builds the UI, and later starts rebuild it when the UI changed. Stop the app with Ctrl+C or by closing the Terminal window.
3. Open http://127.0.0.1:8000 and add VMs as above.

For the demo, double-click `start-demo.command` (or run `./start.command --demo`). The same scripts work on Linux.

If macOS says the file "cannot be opened because it is from an unidentified developer" (this happens when the
project was downloaded as a ZIP), right-click it and choose **Open** once. If it says "permission denied", run
`chmod +x start.command start-demo.command` in the project folder.

## Adding VMs

- **From Navify:** **+ Add VM** (step 1 *Connect to Navify*, step 2 *Pick VMs*) lists the VMs (edge clusters)
  in Navify. See below.
- **From a kubeconfig:** **+ Add VM › Have a kubeconfig?** (upload a file or paste its text). Each context in
  the kubeconfig becomes one
  VM. If the kubeconfig has a single context, you can give the VM a display name.
- **By hand:** drop kubeconfig files into the `kubeconfigs/` folder. New files are picked up at the
  next check.

Either way, the files stay on this computer in `kubeconfigs/`, which git ignores. To remove a VM,
delete its file from that folder.

### From Navify

1. Paste a Control Plane API token (`na-cpapi-…`, from the Control Plane Console: **Tokens > Create Token**)
   and click **Connect**. The app asks Navify (`GET /edges`) for its edge clusters and lists those whose name
   contains `ch-vm-` or `tr-ist-` (`navify_name_filters`). VMs already on the dashboard are marked *already
   added*. If Navify refuses the token, the page says so and asks for another one.
2. Tick the VMs to add (or **Select all**), then click **Add**. For each one the app downloads its
   kubeconfig (`GET /edges/{id}/kubeconfig?m2m=false&wait=true`), saves it in `kubeconfigs/` under the VM's
   name, and checks it. Navify builds each kubeconfig on request, so this can take a few minutes. It runs
   in the background: you can leave the page (or reload it) and keep working. Each VM shows up on the
   dashboard as soon as it is saved, and **Adding N VMs…** in the top bar brings back the progress. Up to 3
   VMs are fetched at the same time; a failed one can be retried from there.

The token is saved on this computer only, in `data/navify-token` (next to the history database; git ignores
`data/`), so you paste it once: after a restart the page is still connected and kubeconfig renewal can use it
right away. It is only sent to the Navify API and never shown back. **Use another token** deletes the file. Demo
data never reads or writes it.

**When the token expires.** The app checks the saved token when it starts and every 15 minutes, and every call to
Navify (listing, adding, renewing) tells it too. Once Navify refuses it (401/403, as with an expired or revoked
token), every page shows **Navify token expired** under the top bar, with a **Paste a new token** button: until
then kubeconfigs from Navify cannot be renewed. The Add VMs page shows *Token expired* and a field for the new
one. If the token says when it expires (a JWT's `exp`), it counts as expired from then on, and a day before, the
banner warns how long is left; the Add VMs page shows it too ("Checked 2 min ago · expires in 4h 58m"). A token
just pasted that Navify refuses (a typo, say) is not kept.
**Sign in with Navify** (with your Navify account instead of a token) is shown but not available yet.

Without a pasted token, the app's own calls to Navify (renewing kubeconfigs, below) sign in with kubelogin, the
same login as the VMs' kubeconfigs: the app runs `kubectl oidc-login get-token` with Navify's issuer and
client id (`navify_oidc_issuer_url`, `navify_oidc_client_id`).

### Kubeconfig renewal

A kubeconfig from Navify only works for 16 hours. Its last line says when it expires, and the VM's edge id
is in that line, in the cluster name and in the server address:

```yaml
# Temporary access to cluster ch-vm-autocu-6932(f893a706-…). Will expire in 16.0 hours at 2026-12-02T23:26:57Z
```

The app reads both from the file itself, so this works the same for kubeconfigs pulled from Navify, uploaded,
pasted or dropped into `kubeconfigs/` by hand. It also records when each one was saved, in
`kubeconfigs/.kubeconfig-sources.json`. If a kubeconfig has no expiry line, it counts as expiring 16 hours
(`kubeconfig_lifetime_hours`) after it was saved.

When the app starts, and then every 5 minutes while it runs, it checks each kubeconfig. One that is due is
downloaded again from Navify with its edge id. By default that happens once it has expired; set
`kubeconfig_renew_early_minutes` to start earlier. The new kubeconfig is compared with the current one: until the old one
expires, Navify may hand back the same kubeconfig. Only a different kubeconfig that expires later replaces the
file, and that VM is then checked again. Otherwise the file is left alone and the app asks again 5 minutes
later.

**A VM that cannot be reached** also gets a new kubeconfig from Navify, whatever its expiry line says: an expired
kubeconfig is the usual cause, and the line can be missing or wrong. When a check finds a VM from `kubeconfigs/`
unreachable, the app asks Navify for its kubeconfig in the background:

- Navify hands back a **different kubeconfig**: it replaces the file and the VM is checked again right away.
- Navify hands back **the same kubeconfig, and it has not expired**: the kubeconfig is not the problem, the VM itself
  is unreachable. The VM says so (*kubeconfig is fine*), and the app does not ask Navify again for that kubeconfig
  for an hour, however often the VM is found unreachable.

While this runs, the main page shows *getting a new kubeconfig…* next to the VM. Getting kubeconfigs from Navify
runs apart from the checks: a check never waits for Navify, and checking one VM (one just added, or one whose
kubeconfig was just renewed) never waits for a check of all VMs to finish.

**Renew by hand:** **Renew kubeconfig** on a VM's page gets its kubeconfig from Navify again right away, whatever its
expiry time says, and even while the app would otherwise wait before asking again. It runs in the background (it can
take a few minutes); the page shows when it is done and what happened: a new kubeconfig (the VM is then checked again
with it), or the same one, still valid, so there was nothing to renew. Every VM from that kubeconfig file gets the
new one. The button is there for kubeconfigs in `kubeconfigs/` that name their Navify edge.

The VM page shows when the kubeconfig expires. It also says so if a renewal fails, for example because you are
not signed in or the kubeconfig names no Navify edge; the app then tries again later. Renewal uses the token
pasted on **+ Add VM** (saved, so also after a restart), else kubelogin.

Things to know about adding from the browser:

- Checking a pasted or uploaded kubeconfig only reads it. Nothing runs, and nothing is saved until you
  click **Add**.
- If the kubeconfig logs in by running a program (an `exec:` entry such as `kubectl oidc-login`), the
  dialog says which program. That program runs on this computer at every check, just as it would for
  kubectl, so only add kubeconfigs from people you trust.
- Adding is only allowed when the app listens on `127.0.0.1`, and only from the dashboard page itself.
  Requests from other websites or other hostnames are refused.

## Manual setup (any OS)

```bash
# backend
python -m venv backend/.venv
backend/.venv/Scripts/pip install -r backend/requirements.txt      # Linux/macOS: backend/.venv/bin/pip

# UI
cd frontend && npm install && npm run build && cd ..

# run
cd backend && .venv/Scripts/python -m app        # --port 8000 --config ../config.yaml
```

## Configuration

Copy `config.example.yaml` to `config.yaml`. Every setting is optional.

| Setting | Default | Meaning |
|---|---|---|
| `interval_minutes` | 15 | How often the check runs |
| `history_days` | 7 | How long history is kept |
| `request_timeout_seconds` | 10 | Per-request timeout to each API server |
| `kubeconfigs` | `kubeconfigs/`, `$KUBECONFIG`, `~/.kube/config` | Files or folders to read |
| `kubeconfig_dir` | `kubeconfigs/` | Where **+ Add VM** saves files. Always read, even when not listed above |
| `extra_path` | – | Folders added to PATH for exec auth plugins |
| `auth_plugin_timeout_seconds` | 120 | How long a login plugin may run, for example while you finish a browser login |
| `exclude_namespaces` | – | Namespaces to ignore completely |
| `display_names` | – | Friendlier names, keyed by cluster id or context name. These override names set in the app |
| `pending_grace_minutes` | 5 | A pod Pending for longer than this is flagged |
| `usage_warning_percent` | 90 | A VM above this CPU or memory % is flagged |
| `critical_namespaces` | `team-autocu` | Problems with pods in these namespaces make a VM Unhealthy; problems anywhere else only make it Warning. Empty: every namespace counts |
| `evicted_unhealthy_count` | 10 | A VM with this many evicted pods or more in `critical_namespaces` is Unhealthy |
| `allow_deleting_evicted_pods` | true | The VM page can delete pods: finished ones (evicted, succeeded or failed, per service or the whole VM), one chosen pod, or every pod of a namespace. `false` keeps the app read-only |
| `navify_api_url` | `https://api.eu1-dev.anywhere.navify.com` | The Navify API used by **+ Add VM** |
| `navify_oidc_issuer_url`, `navify_oidc_client_id` | `…/auth`, `edge-k8s-api` | The login used to sign in to that API (through kubelogin) |
| `navify_name_filters` | `ch-vm-`, `tr-ist-` | Only Navify edges whose name contains one of these are listed |
| `navify_timeout_seconds` | 600 | How long to wait for Navify to build one kubeconfig |
| `kubeconfig_lifetime_hours` | 16 | How long a kubeconfig in `kubeconfigs/` works when it does not say when it expires (Navify's do) |
| `kubeconfig_renew_early_minutes` | 0 | Start renewing from Navify this long before a kubeconfig expires (0: when it expires) |
| `recommendations_file` | `recommendations.yaml` | The advice shown under What to do |
| `default_namespace` | `team-autocu` | The namespace the VM page's service list starts on. A VM without it starts on all namespaces |
| `key_versions` | Software Version: `automation-system-management`, Language Pack Version: `static-content-server` | Versions shown at the top of each VM page: a label and the service (by name) whose version it is. Flagged in amber when most VMs run another version |

The kubeconfig list is re-read on every check, so a new file in `kubeconfigs/` shows up at the next
check. You still need to restart the app after changing `config.yaml`.

## How health is decided

| Thing | Unhealthy (red ✕) | Warning (amber !) | Evicted (purple) |
|---|---|---|---|
| **Pod** | CrashLoopBackOff, ImagePullBackOff/ErrImagePull, CreateContainerConfigError, OOMKilled now, phase Failed or Unknown | Pending longer than 5 min, Running but not Ready, Terminating, a container crashed and restarted since the last check (noting OOMKilled; a container that exited cleanly with code 0 and was started again, as some sidecars do every hour, is not flagged) | `phase=Failed`, `reason=Evicted` |
| **Service** | Worst pod is unhealthy, or 0 of N replicas ready | Fewer ready replicas than desired, a pod has a warning, or the Deployment's conditions say its rollout is stuck (`ProgressDeadlineExceeded`) or it cannot create pods (`ReplicaFailure`) | Evicted pods appear as an "N evicted" badge. They don't turn the service red when its replacement pods are healthy |
| **VM (node)** | NotReady, or not reporting | Memory/Disk/PID pressure, NetworkUnavailable, CPU or memory ≥ 90% | – |
| **Cluster** | Worst VM; **Unreachable** if the API or auth fails | | |

A VM's (and cluster's) own status is only **Healthy**, **Unhealthy** or **Unreachable**. Warnings and evicted
pods on it don't change that status: they show in its Issues column and put it under *Needs attention*.
The exception: a VM with `evicted_unhealthy_count` (default 10) evicted pods or more is **Unhealthy**.

Only unhealthy services in the project's own namespaces (`critical_namespaces`, default `team-autocu`)
make a VM **Unhealthy**. When a VM's only unhealthy services are in other namespaces (kube-system,
monitoring…), it is **Warning** instead. A node that is down and too many evicted pods make it
**Unhealthy** whatever the namespace.

The Issues column says which: an unhealthy `team-autocu` service shows as a red chip, an unhealthy
service elsewhere as an amber "other svc unhealthy" chip. Choose the namespaces on the Settings page
(**Namespaces that make a VM unhealthy**). With none chosen, every namespace counts.

- **CronJobs and Jobs** are judged by their newest pod, so an old failed run doesn't stay red forever.
- **Versions** come from the main container's image tag, as OpenLens shows it
  (`registry/app:1.2.0.3675723` gives 1.2.0.3675723). Only when the image has no usable tag (none, `latest`,
  or a digest) does the `app.kubernetes.io/version` (or `version`) label decide. A service's "usual" version
  is the one most VMs run.
- **Image pulls:** for every container the app reads the image the pod asks for, the image the VM reports
  it runs, and the **digest** the VM pulled (`imageID`, the `sha256:…` OpenLens shows when you hover the
  image). Each pod is then one of:
  - **Pulled:** a digest is present.
  - **Pull failed:** ImagePullBackOff, ErrImagePull or similar. The pod is unhealthy.
  - **Runs another tag:** the VM runs a different tag than the spec asks for. The pod gets a warning
    (`ImageMismatch`).
  - **Pulling:** the pod is still starting.

  Two checks compare builds:
  - **Within a service:** if pods running the same image and tag have different digests (a re-pushed tag),
    the service gets a warning that names the pods. Pods of different images are never compared, even when
    they share a tag, and neither are the "(static pods)" (kube-apiserver, kube-scheduler...) or
    "(standalone pods)" rows, which gather unrelated pods. The warning reads e.g. "1 of 3 pods runs a different image than the others, though all
    are tagged 1.2.0 (web-7d4f-x2k4p)". Hover it to see each digest and the pods running it.
  - **Across VMs:** if a VM runs the usual version but pulled a different digest than most VMs, it is flagged
    as "different build". As with versions, a tie (no clear majority) flags nothing. The VM's status stays
    the same.

- **CPU/memory usage** needs metrics-server in the cluster. Without it the VM page says "no metrics"
  and everything else still works. Next to Memory, the VM page shows the node's **ephemeral storage**
  (its `ephemeral-storage` capacity, as OpenLens shows it).

## Recommendations

Each problem the app finds gets a suggestion: why it happens and what to do, with commands ready to paste.
The advice is in the side panel that opens when you click a pod, under **What to do**, collapsed until you click
an item. A service with advice has a **What to do** link (in the List view) that opens the panel of
a pod the advice is about. Advice about the VM itself (unreachable, node pressure, high CPU/memory, cordoned) is
behind the **What to do** button under the VM's status. On the main page, the **Suggestions** column shows how
many suggestions each cluster has.

**Root causes come first.** For example, DiskPressure evicts pods and blocks new ones from being scheduled, so
an evicted pod's panel shows DiskPressure first (marked "Root cause"), then the advice about the pod itself.
Advice about a whole service, such as running a different version than most VMs, is marked "Whole service".

**Commands fit your setup:**
- The VM's names are already filled in: `kubectl --kubeconfig "<file>" --context "<context>"`.
- Commands that need the VM itself use `talosctl` on Talos and `ssh` on other OSes.
- Commands that change the cluster are marked **⚠ changes the cluster**.

The dashboard itself never changes anything.

**The advice is editable** in [`recommendations.yaml`](recommendations.yaml), which is documented at its top.
Add rules for your own services, change the steps, or link your runbooks. Changes apply on the next refresh. If
an edit breaks the file, the page shows the error and keeps using the last good version.

Steps can also carry an `action` (id, runner, parameters). This is reserved for buttons that run a fix, such
as starting an Azure DevOps maintenance pipeline. The app does not run actions yet (deleting pods has
its own buttons on the VM page).

## Permissions

The check only reads (`get`/`list`): nodes, pods, events, ReplicaSets, Deployments, StatefulSets,
DaemonSets, Jobs and CronJobs, plus `metrics.k8s.io` for usage. If your user can't list something
(for example cluster-wide events), that cluster shows a note and the rest still works.

Pod logs need `get` on `pods/log` in the pod's namespace, as in OpenLens; without it the logs panel says so.

Deleting pods also needs `create` on `pods/eviction` in their namespace, the same permission OpenLens'
**Remove** uses for pods (and `get` on pods, which the check already uses). Without it the page says which pods could not be deleted and why; nothing else is affected.

## Command line

```bash
cd backend
.venv/Scripts/python -m app.collect --problems    # one check, print every non-healthy VM/service/pod
.venv/Scripts/python -m app.collect --json        # full snapshot as JSON
```

## Development

```bash
cd backend && .venv/Scripts/pip install -r requirements-dev.txt && .venv/Scripts/python -m pytest
cd frontend && npm run dev     # UI with hot reload on :5173, proxies /api to the backend on :8000
```

| Path | What it does |
|---|---|
| `backend/app/clusters.py` | Finds kubeconfig contexts and builds API clients |
| `backend/app/collector.py` | The read-only API calls |
| `backend/app/podlogs.py` | Reading a pod's logs, as OpenLens' Logs tab |
| `backend/app/podactions.py` | Deleting pods: finished ones, one pod, a namespace's (the only write) |
| `backend/app/health.py` | Pure health rules (unit-tested) |
| `backend/app/grouping.py` | Maps each pod to its owning workload |
| `backend/app/store.py` | SQLite history and the change log |
| `backend/app/scheduler.py` | The 15-minute job; one lock per cluster, so checking one VM never waits for the others |
| `backend/app/renewal.py` | Renews Navify kubeconfigs: at their expiry time, and when their VM is unreachable |
| `backend/app/main.py` | The API, which also serves `frontend/dist` |
| `backend/app/navify.py` | Lists Navify edges and downloads their kubeconfigs (+ Add VM) |
