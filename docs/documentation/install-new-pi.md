# Install a new Raspberry Pi

This guide takes a new Raspberry Pi from an empty SD card to a running
MPDRussoundPi with HTTPS, the Russound controller on a USB serial adapter and
audio playback on a USB sound device. You run two commands on your computer;
the installer does the rest, including the audio side and the playback page,
and can be run again after any interruption. The configuration (controllers,
zones, inputs, the administrator password) follows in the browser.

## What you need

- A Raspberry Pi 4 or 5 and an SD card of at least 16 GB.
- A USB serial adapter connected to the Russound controller, plugged into the Pi.
- A network: Ethernet is the most reliable; Wi-Fi works too. Give the Pi a fixed
  address in your router (DHCP reservation) for the address you will use below.
- A computer with macOS or Linux, Python 3.11 or newer, Git and an SSH key
  (`~/.ssh/id_ed25519.pub` or similar). This computer is called the
  *controller*: it keeps the Pi's files and runs the installer.

## 1. Prepare the controller (once)

```sh
git clone https://github.com/itcorner/MPDRussoundPi.git
cd MPDRussoundPi
git checkout v1.0.0         # the release you install; a newer one works the same way
python3 -m venv .venv
.venv/bin/python -m pip install -r ansible/requirements-deployment.txt
```

The installer copies its tooling to the Pi from the commit you have checked
out, so keep `tool/` and `ansible/` unchanged and the commit pushed. Check out
the tag of the release you install (`git tag --list 'v*'` lists them); for a
release candidate, its own tag (`v1.0.0-rc.1`) together with
`--version 1.0.0-rc.1` below.

## 2. Flash the SD card

Use the [Raspberry Pi Imager](https://www.raspberrypi.com/software/):

1. **Device:** your Pi model. **Operating system:** *Raspberry Pi OS (other)* →
   **Raspberry Pi OS Lite (64-bit)** (Debian 13 "trixie"). The installer
   refuses other systems.
2. **Customisation** (the gear or "Edit settings"):
   - host name: for example `musicpi` (the Pi is then `musicpi.local`);
   - user name: `musicpi` (any name works; use it below), with a password you
     keep (needed once in step 4);
   - Wi-Fi network and country, if you use Wi-Fi (optional: a Pi prepared over
     Ethernet joins Wi-Fi on site, section 7);
   - time zone and keyboard layout;
   - **Services:** enable SSH with **public-key authentication only** and paste
     your public key.
3. Write the card, put it into the Pi, connect the network and the USB serial
   adapter, and power it on. The first boot takes a few minutes.

Check that the Pi answers: `ping musicpi.local`, or look up its address in your
router.

## 3. Create the Pi's folder and pin its SSH key

```sh
.venv/bin/python -m tool.install_host init --host musicpi --address 192.168.1.105 --user musicpi
```

Use your Pi's host name, its fixed address and the user name from step 2.
The command shows the Pi's SSH host key fingerprint and asks you to type
`trust`. If a monitor is connected to the Pi, compare it there first with
`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`.

Everything the controller keeps for this Pi goes to `~/.config/russound/musicpi/`:
the inventory, the pinned key (`known_hosts`), the target specification, the
selected release, the web configuration, the CA certificate and the evidence of
each deployment. A second Pi gets its own folder.

For any manual SSH command to this Pi, use its pinned key:

```sh
ssh -o UserKnownHostsFile=$HOME/.config/russound/musicpi/known_hosts musicpi@192.168.1.105
```

## 4. Allow passwordless sudo (once)

Raspberry Pi OS does not give the first user passwordless `sudo`, which the
tooling needs. Run this once; it asks for the password from step 2:

```sh
ssh -t -o UserKnownHostsFile=$HOME/.config/russound/musicpi/known_hosts musicpi@192.168.1.105 \
  "echo 'musicpi ALL=(ALL) NOPASSWD: ALL' | sudo tee /etc/sudoers.d/010_musicpi-nopasswd >/dev/null \
   && sudo chmod 0440 /etc/sudoers.d/010_musicpi-nopasswd && sudo -n true && echo sudo-ok"
```

It prints `sudo-ok`. (If you skip this, the installer stops at its first check
and shows the same line.)

## 5. Run the installer

```sh
.venv/bin/python -m tool.install_pi --host musicpi
```

It installs the newest **Stable** release. Options:

- `--version 1.0.0` installs exactly that release (or release candidate);
- `--channel dev` installs the newest development build, for test
  installations; such a Pi follows the Development channel by itself;
- `--verbose` shows details of the deployment steps;
- `--review` lets you approve the three deploy steps yourself (see below);
- `--no-audio` installs without the audio side and the playback page, for a
  Pi without a USB sound device;
- `--no-wifi-setup` installs without the Wi-Fi setup hotspot (section 7), for a
  Pi that always uses Ethernet.

The installer prints one line per step:

| Step | What happens | About |
|---|---|---|
| 1. Checks and packages | Checks the system, `sudo`, free space and the clock; refuses a Pi that is already installed. Installs all pending updates; **if they need a reboot, the Pi reboots by itself** and the installer continues. Adds Docker's repository (after checking its key) and a fixed list of packages without extras. | 10–25 min |
| 2. Trusted tooling | Copies the deployment tools to `/opt/mpdrussoundpi-deploy` | 1–2 min |
| 3. mDNS name | Makes `musicpi.local` reliable | seconds |
| 4. HTTPS | Creates the Pi's own certificate authority and certificate, starts the HTTPS proxy, copies the CA certificate to the Pi's folder | 1 min |
| 5. Updater | Installs the service behind updates from the System page and the daily security updates | 1 min |
| 6. Data and checks | Creates the data folders (without a web configuration: the browser sets it up), renders the container setup, checks the Pi read-only (including the USB serial adapter) | 1 min |
| 7. First deploy | Shows the plan and approves it when it is exactly as expected (below) | 2–5 min |
| 8. HTTPS check | Checks the web app through the HTTPS proxy | seconds |
| 9. Audio and playback | Shows the audio plan and approves it when it is exactly as expected (below): PipeWire for the USB sound device, one MPD per output, the supervisor, the playback agent with its TLS proxy and the stream filter | 2–4 min |
| 10. Playback page | Connects the web app to the agent: shows the deploy plan with the running images and approves it when it is exactly as expected | 1–2 min |
| 11. Wi-Fi setup hotspot | Installs Comitup for choosing a Wi-Fi network on site (section 7). Wi-Fi drops for a moment when it starts; with a cable plugged in it does not start | 1–2 min |
| 12. Finishing | Marks the Pi as installed; the installer refuses it from now on | seconds |

### The three deploy steps and their approval

Steps 7, 9 and 10 each print their plan as JSON. On a new Pi nothing can be
interrupted and you chose the release when you started the installer, so the
installer approves a plan by itself when it is **exactly** what a first
installation must look like, and prints "Approved automatically: …":

- step 7: the images you selected, no adoption of an existing installation,
  no other layout change;
- step 9: the first audio activation (`"mode": "first-install"`), which only
  creates files and stops no service, with the agent reached by its name;
- step 10: the running images and exactly the change "connects the web app to
  the playback agent … at https://mpdrussoundpi-agent:8443".

The plan stays in the Pi's `evidence/` folder, and the approval is bound to
its digest. If anything differs, the installer lists what and asks you to type
`approve <operation-id>`, as it does for every step with `--review`. Updates
from the System page and the manual operator commands always ask. What to look
for when you approve yourself:

#### The first deploy

- `"host"`: your Pi's host name;
- `"deployment"` and, under `"scope"`, `"project"`: `russound`;
- under `"selection"`, `"version"`: the release you expect (`dev-…` with
  `--channel dev`), and `"kind": "release-image-candidate"` for a release.

Progress lines follow ("Pulling the images…", "Checks passed", "Done").
Typing anything else cancels without changing the Pi; run the installer again
to get a new plan.

#### The audio side and the playback page

In step 9 the plan has `"kind": "audio-activation-review"` and
`"mode": "first-install"`. Check the outputs, `"untouched"` (only `docker`
and `packages`) and, under `"agent"`, the proxy address (your Pi's address on
port 8443). Without `~/.config/mpdrussoundpi/config.json` on the Pi the reference
profile is written (USB sound device, three stereo outputs); to use your own,
create that file on the Pi before step 9. The audio checks must all pass,
including the agent through the proxy.

In step 10 the plan is a normal deploy with the running images; its
`"layout_change"` reads "connects the web app to the playback agent … at
https://…:8443". Afterwards the Playback page lists the outputs.

## 6. After the installation

The installer ends with the address and the command to reset the admin password later.

1. **Trust the Pi's certificate authority** on each device you use, once. Open
   `http://musicpi.local/ca/` and follow the instructions, or install
   `~/.config/russound/musicpi/web-ca.crt`. Compare the fingerprint the page
   shows with the one from step 4 of the installer. Without it, browsers warn
   about the certificate.
2. **Open `https://musicpi.local` right away.** Without a configuration every
   page leads to the guided setup (`/setup`, without the menu until it is saved).
   Its first step sets the **administrator password**: whoever opens the setup
   first sets it, so do not leave a new installation waiting on a shared
   network. Replacing a Pi or its SD card? Choose **Restore from a backup** on
   the welcome step instead ([back up and restore](./backup-and-restore.md)).
   Otherwise enter the controllers, name the zones and inputs, choose the
   radio station each playback output starts with (or skip it and choose later
   on the Playback page), review and save. Nothing plays before that. Until it
   is saved, **Shut down the Pi** at the bottom of each step powers the Pi off
   safely (before the password step for anyone; afterwards it asks for the
   administrator password first). The last step shows what the Pi observed since saving: gateway,
   controller, playback agent and audio readiness, each with its age.
3. Check the update channel on the System page. To run the setup again later,
   sign in (admin mode) and use **Run the guided setup again** at the bottom
   of the configuration page; guests do not see the link.

   To reset a forgotten admin password (it asks twice):

   ```sh
   ssh -t -o UserKnownHostsFile=$HOME/.config/russound/musicpi/known_hosts musicpi@192.168.1.105 \
     'sudo docker exec -it $(sudo docker ps -qf name=russound-web) python -m web.admin_auth set --file /data/russound-admin.scrypt'
   ```

   The installer installs no web configuration, so every deploy review shows
   `configuration: absent` until you save the setup. To bring back an earlier
   Pi, restore its backup in the guided setup
   ([back up and restore](./backup-and-restore.md)). Alternatively, put a
   configuration file into `~/.config/russound/musicpi/russound_config.json`
   before you start the installer; an existing configuration on the Pi is kept.

Later updates of the app and of the Pi's packages come from the System page.
Download a backup there once the setup is saved
([back up and restore](./backup-and-restore.md)).

## 7. On site: join another Wi-Fi network

A Pi prepared at home keeps the home network, but at its final place it needs
that network's Wi-Fi. You do not need its password in advance, nor a computer:

1. **Power the Pi on without an Ethernet cable.** It tries the networks it
   knows. When none is in reach, after about half a minute it opens the **open
   Wi-Fi network `musicpi-setup`** (`<host name>-setup`).
2. **Connect a phone to `musicpi-setup`.** The setup page opens by itself
   (a captive portal). If it does not, open `http://10.41.0.1`.
3. **Choose the network** and enter its password. The phone loses the setup
   network; the Pi joins the chosen one (it may take a minute and a second
   attempt). Then `musicpi-setup` disappears.
4. **Open `https://musicpi.local`** from a device on that network. Its
   certificate gains the new address within five minutes, and radio streams use
   the network's own DNS server; nothing else needs to change. Each new device
   trusts the Pi's certificate authority once (section 6, step 1).

Good to know:

- **Shut down without a network:** on the setup page, open **Shut down the Pi**
  at the bottom and confirm. Wait until the green light on the Pi has stopped
  flickering, then unplug the power.
- **No `musicpi-setup`?** With an Ethernet cable plugged in it never appears
  (the Pi is on the network through the cable; unplug it, or change Wi-Fi there).
  It also does not appear while a known network is in reach.
- **While `musicpi-setup` is up** the Pi has no Internet: radio stops, and the
  web app is not reachable (the setup page uses its port). Everything resumes
  once the Pi has joined a network. Rooms keep working from the Russound
  keypads.
- **It keeps trying.** While it waits, the Pi looks for known networks every
  few minutes, so after a power cut it rejoins a router that starts later. The
  home network stays known, so the Pi joins it again at home.
- **Anyone in range can use `musicpi-setup`** while it is up, because it has no
  password (decided for easy setup); they can also shut the Pi down from it. It
  exists only while the Pi has no network; the administrator password protects
  everything else.
- **A Pi installed before the hotspot existed** gets it from the controller:

  ```sh
  .venv/bin/ansible-playbook -i ~/.config/russound/musicpi/inventory.yaml \
    ansible/playbooks/deploy-wifi-setup.yml
  ```

  With Wi-Fi as the only connection it drops for a moment when Comitup starts.

### Which networks work

The Pi is made for a normal home network:

- **Wi-Fi with WPA2- or WPA3-Personal** (one password). Networks with a sign-in
  page (hotels, guest networks) or a login per person (WPA-Enterprise) are not
  supported.
- **Addresses outside `172.17.0.0/16` and `172.18.0.0/16`.** Docker uses these
  ranges on the Pi, so it cannot answer devices in a network that uses them.
- **Internet access with time synchronization (NTP).** The Pi has no clock of
  its own; radio, updates and certificates need the correct time.
- **mDNS allowed** between the devices, for `musicpi.local` and for the phone
  app to find the Pi. Without it, open the Pi by its address.

**Plugging in a cable while the radio plays over Wi-Fi** stops the streams for
up to a minute; they start again by themselves. Plug the cable in before you
start the radio, or accept the short break.

### After a move: the Pi's new address on the controller

In another network the Pi gets another address. The web app, the phone app and
`musicpi.local` follow it by themselves. The controller's commands (the
installer, the playbooks, the SSH commands in this guide) use the address in the
Pi's folder; change it there before the next one, in two files:

```sh
cd ~/.config/russound/musicpi
NEW=192.168.0.23   # the Pi's new address, from the router or `ping musicpi.local`
sed -i.bak "s/ansible_host: .*/ansible_host: $NEW/" inventory.yaml
sed -i.bak "s/^[^ ]* /$NEW /" known_hosts
rm inventory.yaml.bak known_hosts.bak
```

The SSH host key stays the same, so the pinned key keeps protecting the
connection. Use the new address in the manual commands of this guide too. Leave
`audio.json` as it is: its `proxy_host` is a name in the playback proxy's own
certificate, and the next audio deploy refuses a certificate that names another
address than this field.

## 8. Activate audio by hand

The installer does this in step 9; use this section for a Pi installed before
that step existed, or to activate again after a recovery. It runs from
the code of the Pi's tooling commit. It configures PipeWire for the USB audio
device, writes one MPD instance per output and starts the supervisor. It also
starts the playback agent with a new token, its TLS proxy on port 8443
(certificate for the fixed name `mpdrussoundpi-agent` and the Pi's address), and
the filter that lets MPD reach public
stream servers only. It puts copies of the token and the proxy certificate into
the web app's secrets folder; step 8 connects the web app's playback page.

Before the first activation you may edit the audio configuration: without
`~/.config/mpdrussoundpi/config.json` on the Pi, the activation writes the
reference profile (USB sound device, three stereo outputs). An existing file is
never overwritten.

```sh
D=$HOME/.config/russound/musicpi
.venv/bin/python -m tool.install_host audio --host musicpi   # if $D/audio.json is missing or has no "agent"
.venv/bin/python -m tool.deployment_operator audio-deploy --host 192.168.1.105 --user musicpi \
  --known-hosts $D/known_hosts --evidence $D/evidence --spec $D/audio.json --verbose
```

The review lists every file it creates or regenerates, the units it stops and
starts, the tooling commit and the interruption, and for the agent the proxy
address, the sources allowed to reach it (the web app's Docker network and the
Pi itself) and the DNS resolvers the filter allows. Type `approve <operation>`
to continue. A backup of everything it changes reaches this computer and is
verified before anything is written. Afterwards each MPD instance answers, the
routes and gains are as configured, the agent answers through the proxy and
MPD runs inside the filtered slice.

`install_host audio` names the agent after the Pi and uses the address from
step 3, which must be a fixed IPv4 address. A file from before the agent step
(audio only) is moved aside to `audio.json.schema-1`.

Pis installed before the audio packages joined the installer need them first:
`sudo apt-get install mpc pipewire-pulse wireplumber pulseaudio-utils ffmpeg`.

**If the activation fails**, nothing is undone by itself. The message names
what did not work, and the Pi stays reserved until you recover it:

```sh
OP=<operation from the review>
# The backup reached this computer (evidence/$OP and evidence/$OP.backup-identity.json exist):
.venv/bin/python -m tool.deployment_operator audio-recover --host 192.168.1.105 --user musicpi \
  --known-hosts $D/known_hosts --evidence $D/evidence --deployment russound-audio --operation $OP \
  --backup $D/evidence/$OP --backup-sha256 $(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['manifest_sha256'])" $D/evidence/$OP.backup-identity.json)
# It stopped before the backup (no files were changed): the same command without --backup and --backup-sha256.
```

The recovery shows its own review. It puts the backed-up files back, moves the
files the activation created aside to `<name>.failed-<recovery>` (nothing is
deleted) and starts the units that ran before.

## 9. Connect the playback page by hand

The installer does this in step 10. By hand, after a successful activation
with the agent (section 8), connect the web app to it:

```sh
.venv/bin/python -m tool.connect_playback --host musicpi --verbose
```

It writes a second Compose input on the Pi next to the first
(`russound-compose-playback.json`, the first one stays). `target.json` in the
Pi's folder points to the new input and now requires the playback check. The
previous copy is kept as `target.json.before-playback`. The updater gets the
new `target.json` too, so updates from the System page keep the connection.
Then the usual deploy review starts with the running images; it names the
change ("connects the web app to the playback agent musicpi at
https://mpdrussoundpi-agent:8443"). Approve it like the first deploy. The web app
restarts once, and the deploy completes only when its playback health is `ok`.

The web app reaches the agent by the fixed name `mpdrussoundpi-agent`: the web
container maps it to the Pi's Docker address (`extra_hosts:
mpdrussoundpi-agent:host-gateway`), so a new DHCP lease, plugging in Ethernet or
another network do not break the playback page. `audio.json` says so with
`"access": "local"` for the agent.

**A Pi connected by address** (installed before 2026-11-29, `audio.json` without
`access`): add `"access": "local"` to the agent in `~/.config/russound/musicpi/audio.json`,
run `audio-deploy` (section 8; the review shows the new proxy certificate for the
name and the address, `certificate: replace`), then run `tool.connect_playback`
again. It writes `russound-compose-playback-name.json`, keeps the previous
`target.json` as `target.json.before-agent-name`, and its review names the switch
("switches the playback connection of agent musicpi from https://192.168.1.105:8443
to https://mpdrussoundpi-agent:8443 …"). Until the switch the web app keeps
working by address, because the new certificate names the address too.

Afterwards the Playback page shows the outputs and their stations. If a step
stops, fix what the message names and run the same command again; finished
steps are skipped.

## If the installer stops

Fix what the message names and **run the same command again**; it continues
where it stopped and skips what is done.

| Message | What to do |
|---|---|
| "The tooling needs passwordless sudo" | Step 4 of this guide |
| "The clock is not synchronised yet" | Wait a minute after boot (network time) |
| "At least 4 GB must be free" | Use a larger SD card |
| "supports Raspberry Pi OS Lite (64-bit) based on Debian 13 only" | Flash the image from step 2 |
| "This Pi already has an MPDRussoundPi installation" | The installer is for new cards; update an installed Pi from the System page |
| "Docker's key has fingerprint …" | Stop and report it: the downloaded key is not Docker's |
| Preflight fails ("serial", "device") | Plug in the USB serial adapter, check `ls -l /dev/ttyUSB0` on the Pi |
| "tool/ or ansible/ has local changes" / "is not pushed" | Commit and push, or check out the unchanged commit |
| "The Pi's tooling is at …, not this checkout's …" | Check out the commit the installation started with |
| "The first deploy did not complete" | Read the message and the files in the Pi's `evidence/` folder before anything else |
| "The audio activation did not complete" | Read its message; recover with `audio-recover` (section 8) before running the installer again |
| "The playback connection did not complete" | Read its message; the same command continues (finished parts are skipped) |

The installer never deletes anything on the Pi. It approves a deploy step only
when its plan is exactly that of a first installation (see above), never an
update.
