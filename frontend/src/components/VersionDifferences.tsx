import { ChevronRight, GitCompare } from "lucide-react";
import { Fragment } from "react";
import { shortDigest, ver } from "../format";
import type { VersionDrift, VersionGroup, VMDetail } from "../types";

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** What one version group is: its version, or for a build difference the image build of that version. */
function groupLabel(d: VersionDrift, g: VersionGroup): string {
  return d.kind === "build" ? `${ver(g.version)} · build ${shortDigest(g.digest)}` : ver(g.version);
}

/** One differing service: this VM's version and the usual one; opened, every version in the fleet and its VMs. */
function DriftRow({ d, groups, self }: { d: VersionDrift; groups: VersionGroup[]; self: string }) {
  const mine = d.kind === "build" ? `build ${shortDigest(d.digest)}` : ver(d.version);
  const usual = d.kind === "build" ? `build ${shortDigest(d.usual_digest)}` : ver(d.usual);
  return (
    <li>
      <details className="drift-service">
        <summary>
          <ChevronRight size={14} className="drift-chevron" aria-hidden />
          <span className="drift-name">{d.service}</span>
          <span className="small muted">this VM</span>
          <span className="version-tag drift">{mine}</span>
          <span className="small muted">most VMs</span>
          <span className="version-tag">{usual}</span>
          {groups.length > 0 && <span className="small faint">{plural(groups.length, d.kind === "build" ? "build" : "version")} in use</span>}
        </summary>
        {groups.length ? (
          <ul className="drift-groups">
            {groups.map((g) => {
              const here = g.vms.includes(self);
              return (
                <li key={`${g.version}|${g.digest}`} className={here ? "here" : ""}>
                  <span className={`version-tag ${here ? "drift" : ""}`}>{groupLabel(d, g)}</span>
                  <span className="drift-count">{plural(g.vms.length, "VM")}</span>
                  <span className="drift-vms">
                    {g.vms.map((name, i) => (
                      <Fragment key={name}>
                        {i > 0 && ", "}
                        {name === self ? <strong>{name} (this VM)</strong> : name}
                      </Fragment>
                    ))}
                  </span>
                </li>
              );
            })}
          </ul>
        ) : (
          <p className="small faint drift-groups">No other VM runs this service.</p>
        )}
      </details>
    </li>
  );
}

/**
 * The services whose version (or image build) differs from most VMs, folded away: with many differences it would
 * push the page down, and a different version is not always a problem (e.g. a VM trying a new release). Each
 * service opens to show which VMs run which version.
 */
export function VersionDifferences({ vm }: { vm: VMDetail }) {
  const n = vm.version_drift.length;
  if (!n) return null;
  return (
    <details className="strip-drift">
      <summary>
        <ChevronRight size={15} className="drift-chevron" aria-hidden />
        <GitCompare size={15} aria-hidden />
        <strong>{plural(n, "service")} on a different version than most VMs</strong>
        <span className="small faint">Open to see which VMs run which version.</span>
      </summary>
      <ul className="drift-list">
        {vm.version_drift.map((d) => (
          <DriftRow key={`${d.service}|${d.kind}`} d={d} groups={vm.version_spread[d.service] ?? []} self={vm.name} />
        ))}
      </ul>
    </details>
  );
}
