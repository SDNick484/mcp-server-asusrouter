# Hardware validation checklist: writes

**Every step here changes the router.** It is the counterpart of [HARDWARE_VALIDATION.md](HARDWARE_VALIDATION.md), which
changes nothing and stays that way: run that one first, and never mix the two in one sitting. This one checks the write
tools ([README](README.md#write-tools)), which are off unless the owner switches them on, and the router behaviour they
rely on, which is in the same registry (`src/asusrouter_mcp/assumptions.py`).

**Where it stands.** Nothing here has run. No write tool has ever changed a real router.

Only the router's owner runs it, on their own router, with an assistant. The steps are not numbered: each is named after
the one tool it checks, stands alone, and can be run in any order, except that `the framework` comes first, together
with the first write tool there is.

## Before you start

1. The steps of the read-only checklist that apply have run, and `mcp-server-asusrouter doctor --login` passes.
2. Nobody else needs the network for the next half hour, and you can reach the router's web UI from a device on a cable.
3. **A way back.** In the web UI, open Administration, Restore/Save/Upload Setting, and save the settings to a file on
   that device. The file holds the router's passwords: keep it out of the repository, and delete it afterwards.
4. Switch the write tools on for this pass only. In the server's env file set `ASUSROUTER_ENABLE_WRITES=true` (and
   `ASUSROUTER_ENABLE_DISRUPTIVE=true` only for a step whose Kind is `reboot`), restart the server, and check that the
   assistant now lists the write tools you expect and no others.
5. When you are done, take both lines out again, restart, and check that only the six read-only tools are listed.

### Ground rules

- **One change at a time.** Finish a step, its Undo included, before the next. Change nothing else in the web UI
  meanwhile, except where a step says so.
- **Preview first, and read it.** The assistant shows the whole preview (`current`, `changes`, `effect`, and `request`).
  You say yes or no. If the preview is not what the step says it should be, stop there: nothing has changed yet.
- **The web UI is the witness.** What the tool reports is what is being checked, so it is never its own evidence. After
  each change, reload the web UI page the step names.
- **Kinds of step.** Each step has a Kind:
  - `changes a setting`: one setting changes and is put back. Nothing should drop.
  - `changes a setting, service interruption`: the same, and some or all devices lose the network for a short time.
  - `reboot`: the router or a node restarts.
- **Stop on a surprise.** If an answer is `unconfirmed` or `not_applied`, look at the web UI before anything else, and
  do not repeat the change to see what happens. If a setting is not what it was before the step and Undo does not put it
  back, set it by hand in the web UI, or load the saved settings file.
- **Placeholders only**, exactly as in the read-only checklist: no real MAC, address, hostname, SSID, or serial in the
  registry, in this file, in a PR, or in a report.

### Recording a result

As in the read-only checklist ([Recording a result](HARDWARE_VALIDATION.md#recording-a-result)): the registry entry of
each id on the Verifies line gets `hardware-verified` or `hardware-contradicted` and a `note` with the model, the
firmware, the date, and what was seen. The status in the table below and in the README changes with it, and a dated
Result goes under the step. An id with several steps changes only when all of them agree, or when one contradicts it.

## Which write step confirms what

One row per id. An id is listed here or in the read-only checklist, never in both.

| Id | Write steps | Status |
|---|---|---|
| AR-018 | the framework | `simulator-only` |
| AR-019 | the framework | `simulator-only` |
| AR-020 | asusrouter_set_client_block | `simulator-only` |
| AR-022 | asusrouter_set_guest_network | `simulator-only` |
| AR-024 | asusrouter_set_leds | `simulator-only` |
| AR-026 | asusrouter_set_port_forward | `simulator-only` |
| AR-028 | asusrouter_reboot | `simulator-only` |
| AR-029 | asusrouter_reboot | `simulator-only` |
| AR-030 | asusrouter_reboot | `simulator-only` |

## Write steps

### Write step: the framework

**Verifies:** AR-018, AR-019.

**Kind:** changes a setting

**Before:** Pick the write tool whose change matters least and is easiest to see (LEDs, when that tool exists), and note
the setting's value in the web UI. Read that tool's own step too: this one uses the tool to check what all of them
share.

**Do:** Ask for a change and get the preview. (1) Let it lie for more than two minutes, then confirm it. (2) Get a new
preview, change the same setting by hand in the web UI, and confirm the preview. Put the setting back by hand. (3) Get a
new preview, and confirm it within two minutes. Note the time until the answer, then reload the web UI page. (4) Send
the same confirmation once more. (5) Ask for the same change again without a token.

**Confirms:** (1) fails with `confirm_token_expired`, and the web UI shows nothing changed. (2) answers `state_changed`
with a new preview (or `no_change`, if your change by hand was the one asked for), and again nothing but your own change
shows. (3) answers `applied`, the web UI shows the new value, what it controls really changed (the LEDs went dark, say),
and the server's log says `accepted: True`. This is the first proof that the router takes a change in the form this
server sends it: a JSON body with every value as text. (4) fails with `confirm_token_used`. (5) answers `no_change`.

**Contradicts:** (3) answers `not_applied`, and the web UI still shows the old value: the router did not take the
request in this form. Do not try again. Record it under AR-018 with the `accepted` value from the log, because the
library's older version sent the same fields in another form. The value was saved, but what it controls did not change:
the settings were taken and the service did not run, which is AR-018 too. `accepted: False` in the log while the change
was made, or `accepted: None`: the answer does not mean what AR-018 says, or says nothing. `not_applied` while the web
UI shows it was made, or `applied` while it does not: the read-back does not mean what AR-019 says, or needs longer. Any
change after (1), (2), or (4) is a defect in the server, not in an assumption: stop the pass and switch the write tools
off.

**Undo:** Use the tool to set the value back, with its own preview and confirmation, and check it in the web UI.

**Record:** AR-018 and AR-019, with the tool that was used, `accepted`, `router_needs_seconds` if it was given, and how
long the change took to show. For AR-018 say whether the JSON body took effect: both that the setting was saved and that
the service ran. AR-018 on this one service does not cover a mode without a service: say so in the note.

**Result:** not run.

<!-- Each write tool adds one step under its own comment: "### Write step: <tool name>", with the same parts. -->

<!-- block or unblock a client -->

### Write step: asusrouter_set_client_block

**Verifies:** AR-020.

**Kind:** changes a setting, service interruption

**Before:** Pick a device of your own that nobody else needs, on Wi-Fi, with a fixed (not private) MAC, and that is not
the one running the assistant or the server. In the web UI open the parental control page (its menu name depends on
the firmware) and note whether it is on and every entry in it. Keep that note out of the
repository. The device should have no entry yet.

**Do:** (1) Preview `blocked: true` for the device, and compare `current.blocked_clients`, `current.parental_control`,
and the lists in `request` with the page. (2) Confirm it. Try the internet and a LAN page from the device, and reload the
web UI page. (3) Preview and confirm `blocked: false`, and try the same again. (4) If parental control was off before and
no entry was switched on, you have also seen it being switched on: note it. If it was on, and there is no other active
entry, you may switch it off in the web UI and repeat (1) and (2). (5) With one entry you made by hand with a schedule,
ask to block that device.

**Confirms:** (1) matches the page. (2) answers `applied`, the device has no internet but still reaches the router, the
page shows it blocked (on the page or in the network map's client detail), and every other entry is as noted. (3) answers
`applied`, the internet is back, and the other entries are as noted. (5) fails with `write_refused` and changes nothing.

**Contradicts:** The preview shows lists that differ from the page, or is refused as not understood: the keys or their
form differ. `applied` while the device still has internet: a block is not this entry, or needs another switch or
service. `not_applied`: the lists were not saved this way. Any other entry changed, reordered, or lost: stop, put it back
from your note or the saved settings file, and switch the write tools off. `request` is what was sent: compare it with
the router's lists before blaming the assumption.

**Undo:** Unblock the device with the tool, then in the web UI remove its entry, remove the schedule entry made for (5),
and set the parental control switch back to what you noted.

**Record:** AR-020: the model and firmware, whether (2) really cut the internet and (3) restored it, whether the switch
had to be on, what the page showed, how long connections dropped, and how the stored entries differed from the ones sent.

**Result:** not run.

<!-- guest network on or off -->

### Write step: asusrouter_set_guest_network

**Verifies:** AR-022.

**Kind:** changes a setting, service interruption. The router restarts its radios twice, once for the change and once
for its undo, and every Wi-Fi device on every network drops for a moment each time.

**Before:** Pick a time when nobody minds the Wi-Fi dropping, and run the server and the web UI from devices on a cable.
There must be a guest network that is on already, with a device on it that you can watch; do not create one for this
step. In the web UI, note every network's name, whether it is on, its bands, and its schedule. On the watched device,
save the guest network so that it joins again by itself. Call `asusrouter_get_wifi` and note its `guest_networks`.

**Do:** (1) Ask for the preview of switching that guest network off, by the `ssid` `asusrouter_get_wifi` shows. Stop
here if it is refused, and read the message. Otherwise read `current`, and compare the list in `request` (`sdn_rl`)
with the web UI: one entry per network, and exactly one flag (the third column) that differs from how things are. (2)
Confirm it. Time how long Wi-Fi is gone for a device on the main network. Reload the web UI's network page, look for the
guest network's name with a phone near the router and near each AiMesh node, and call `asusrouter_get_wifi` again. (3)
Switch it on again with its own preview and confirmation, and check the same things.

**Confirms:** (1) a preview, not a refusal, with `profile_enabled` and `access_points_enabled` both `on` and the
`schedule` the web UI shows. (2) answers `applied`; the web UI shows the guest network off and every other network as
you noted it; its name is gone from the air on every band, at the router and at each node; the main network is back
after a short drop; and the guest slots `asusrouter_get_wifi` shows for that name say `enabled: false`. (3) answers
`applied`, and the watched device joins again by itself, with the password it had.

**Contradicts:** (1) A refusal on a router whose web UI manages guest networks. "Cannot tell" means that `mtlancfg` is
not in `rc_support`, or that `sdn_rl` is empty: note which kind the web UI looks like, because the family is then found
in another way than AR-022 says. "No existing guest network has exactly this name" means that the profile has another
type, or that its name is not in `apg{n}_ssid`. "Not in a form this tool can send back" means that the list has other
columns or characters. (2) `applied` while the network is still on the air, on any band or at a node: the flags were
saved, and the services did not act on them or another setting decides. `not_applied` or `unconfirmed`: see the
framework step. Any other network that changed, went missing, or stayed off: stop the pass, use the Undo, and switch the
write tools off.

**Undo:** (3) is the undo. If it does not bring the network back, switch it on in the web UI. If any other network is
changed or missing, restore the settings file you saved before you started.

**Record:** AR-022, with the model and firmware, the profile's type (`LEGACY` or `Guest`) and whether its index and AP
group number were the same, `accepted` from the log, how long the radios were gone, whether the nodes followed, and
whether `asusrouter_get_wifi` agreed. One type confirmed does not confirm the other: say which one it was. Do not copy
the network names or the list itself.

**Result:** not run.

<!-- LEDs on or off -->

### Write step: asusrouter_set_leds

**Verifies:** AR-024.

**Kind:** changes a setting

**Before:** Have the router and a node where you can see their LEDs. Write down whether each is lit, and what the web
UI's LED switches show for each (the AiMesh page, and any other LED switch there is). Start with the router's LEDs
on. `Do not disturb` or a night schedule would hide the result: have none running.

**Do:** (1) Ask for the LEDs off, read the preview, and confirm it. Look at the router and at each node, and reload the
web UI pages. (2) Ask for the LEDs on, confirm, and look again. (3) Switch the router's LEDs off on the web UI's AiMesh
page only, then ask the tool for the LEDs off, and read `current` without confirming. (4) Ask for the LEDs on, and
confirm.

**Confirms:** The preview's `current` matches what you see, with `aimesh_setting` `on` rather than `not reported`. (1)
and (2) answer `applied`, the router's LEDs go dark and light again, the web UI's switches agree, and no device drops.
(3) shows `aimesh_setting` `off`, with `leds` `off` or `mixed`. (4) answers `applied` and the LEDs light. Note for (1)
and (2) what each node's LEDs did: that is the answer to what is not known, whichever way it goes, and neither way
contradicts AR-024.

**Contradicts:** `applied` while the router's LEDs did not change: the setting or the service is not what switches them.
`not_applied` with `leds` `mixed`: the AiMesh entry does not follow a change made through the setting. An answer of
`write_refused` for a blank or not understood value once a minute has passed, or `unconfirmed` after a change: blank is
not passing, or the values are others. (3) leaves `aimesh_setting` `on`: the AiMesh page does not keep its state where
this server reads it. A device losing the network: the service does more than switch LEDs.

**Undo:** Use the tool, with its preview and confirmation, to set the LEDs as they were at the start, and check each
device. If a node differs from how you found it, set it on the web UI's AiMesh page.

**Record:** AR-024: what the router's and each node's LEDs did at (1) and (2), what `router_setting` and
`aimesh_setting` showed at each preview, whether (3) showed `mixed` or `off`, and how long a change took to show.

**Result:** not run.

<!-- port forward add or remove -->

### Write step: asusrouter_set_port_forward

**Verifies:** AR-026.

**Kind:** changes a setting, service interruption

**Before:** A rule made here is reachable from the internet until it is removed, so point it at a device on your LAN
with nothing listening on the port you use, and do the whole step in one sitting. In the web UI, open WAN, Virtual
Server / Port Forwarding. Write down whether it is on, and every rule, column by column, in a place outside the
repository. Switch it on if it is off (its rules then take effect: check them first). If there are no rules, add by hand
one with a port range and one with only the required fields, so that the list the tool reads has both.

**Do:** (1) Preview an add:
`external_port` 50080, `protocol` TCP, a `lan_ip` of the device above, `internal_port` 80, `name` `validation`. Compare
`current.rules` with the web UI, row by row. (2) Confirm it, and reload the web UI page. (3) With a listener started on
the device's port 80, connect to port 50080 of the WAN address from a connection outside your network, then stop the
listener. (4) Remove the rule with the tool. (5) Add a range, `external_port` `50090:50095` with no `internal_port`,
check how the web UI shows it, and remove it. (6) Switch port forwarding off in the web UI, ask for the add again, then
switch it back.

**Confirms:** (1) every rule reads as the web UI shows it. (2) answers `applied`, the web UI shows the one new rule with
its name, ports, address, and protocol in the right columns, and every other rule unchanged. (3) the connection reaches
the listener. (4) answers `applied`, the rule is gone, every other rule is unchanged, and the outside connection now
fails. (5) the web UI shows one range rule, and removing it leaves the others. (6) the add answers `write_refused`,
saying port forwarding is off.

**Contradicts:** (1) a `write_refused` about the list, or rules that differ from the web UI: the list is stored in
another form; write down the refusal and which column or character it was, without the values. (2) `not_applied` or
`applied` without the rule in the web UI, a rule with columns shifted, or another rule changed or gone: stop, restore
the rules by hand or from the saved settings file, and switch the write tools off. (3) no connection although the web
UI shows the rule (check first that the WAN address is public): saving and `restart_firewall` did not put it into
effect. (5) the range is shown or applied as something else. (6) the add is offered: `vts_enable_x` does not say what
the switch is.

**Undo:** Remove both rules with the tool, or in the web UI if it refuses. Remove any rule added by hand, put the
on or off switch back as it was, and compare the page with what you wrote down.

**Record:** AR-026, with how each part went, whether the web UI's own rules carried a trailing column, and, for the
rules you made by hand, how the tool showed them.

**Result:** not run.

<!-- reboot the router or one node -->

### Write step: asusrouter_reboot

**Verifies:** AR-028, AR-029, AR-030.

**Kind:** reboot

**Before:** Everyone on the network knows that it goes down, twice. You can reach the power plug of the router and of
the node, because the way back from a restart that hangs is to unplug it. If the server admits an Access service token,
`MCP_AUTOMATION_TIERS=read` is set. The mesh is healthy: `asusrouter_get_topology` shows the node `online`. Note
`uptime_seconds` from `asusrouter_get_status`, and how the node's light looks when it is running.

**Do:** (1) Ask for a restart of the node, by its MAC, and read the preview. Compare `clients` with the devices the web
UI lists on that node (AiMesh, the node, its clients). Confirm, and watch the node's light, the router's light, and the
web UI's AiMesh page with a clock at hand. Then read `uptime_seconds` again. (2) When everything is back, ask for a
restart of the router, read the preview, and confirm. Watch both lights again. Ask for `asusrouter_get_status` once a
minute, and no more often, until it answers with `stale` false. (3) Only when a node next is `stale`, which may be
months from now: note its state and evidence from `asusrouter_get_topology`, ask for a restart of that node, read the
preview, confirm once, and watch for ten minutes. Do not provoke this state, and do not send the request again.

**Confirms:** (1) The answer is `unconfirmed`. The node, and only the node, restarts (its light goes through its start
sequence), the clients in the preview are the ones that drop, and the router's `uptime_seconds` has kept rising. That is
AR-029. (2) The answer is `unconfirmed`, the router restarts and the node does not, and the first `uptime_seconds` with
`stale` false is shorter than the time since you confirmed. That is AR-028. (3) The preview says that it is not known
whether the request reaches the node. Then either answer settles the question in AR-030: the node restarts and comes
back `online`, or nothing happens to it. In both cases the router's `uptime_seconds` has kept rising.

**Contradicts:** (1) The router, or another node, restarts too: stop the pass, switch the write tools off, and record it
under AR-029. This is the case the tool must never cause. Nothing restarts within ten minutes: AR-029, with `accepted`
from the server's log. (2) The node restarts as well, or nothing does, or the router restarted and its `uptime_seconds`
did not start again: AR-028. (3) The router or another node restarts: stop as in (1), and record it under AR-030. A
client that dropped in (1) without being in the preview is not a contradiction if it is on a cable: note it, because
the preview warns of that. An answer of `applied` anywhere is a defect in the server.

**Undo:** Nothing to put back: a restart changes no setting. If the router or the node is not back after ten minutes,
unplug it, wait ten seconds, and plug it in again. If a setting is not what it was, load the saved settings file.

**Record:** AR-028, AR-029, and AR-030, each with the model, the firmware, the `accepted` value from the log, and how
long the device was gone, from the light and from the web UI. For AR-028 say whether an answer came before the router
went down. AR-030 stays `simulator-only` until part (3) has run. When it has, say in the note which way it went, and
change the tool's preview and the README to say what was seen.

**Result:** not run.
