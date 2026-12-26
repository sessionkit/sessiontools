/**
 * seat.ts: a pi seat's sidecar, so `session list` and `session get idle` see it
 * (sessiontools, pi seats packet 2).
 *
 * Claude Code writes ~/.claude/sessions/<pid>.json for each of its sessions, and
 * sessiontools reads it (claude_code.py). pi writes none, so this extension writes
 * one in the same shape, in its own folder: $SESSION_PI_SIDECAR_DIR, which
 * session start sets from claude_code.pi_sidecar_dir (vendor.seat_env), never
 * Claude Code's. With none set, this pi was not started as a seat: no file.
 * `status` is busy from agent_start to agent_end, else idle; the file goes at
 * session_shutdown, and a crash leaves one that `session list` drops by its pid
 * and procStart (procs.same_process).
 *
 * procStart is the encoding procs.parse_start reads: `ps -o lstart=` in UTC and
 * the C locale on macOS; on Linux field 22 of /proc/self/stat (clock ticks since
 * boot), as Claude Code writes it there.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { execFileSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";

function quiet(cmd: string, args: string[], env: Record<string, string> = {}): string {
	try {
		return execFileSync(cmd, args, {
			encoding: "utf8",
			env: { ...process.env, ...env },
			stdio: ["ignore", "pipe", "ignore"],
		}).trim();
	} catch {
		return "";
	}
}

function procStart(): string {
	if (process.platform === "linux") {
		try {
			const stat = fs.readFileSync("/proc/self/stat", "utf8");
			// The command name (field 2) may hold spaces: count from the last ')'.
			return stat.slice(stat.lastIndexOf(")") + 2).split(" ")[19] ?? "";
		} catch {
			return "";
		}
	}
	return quiet("ps", ["-o", "lstart=", "-p", String(process.pid)], { TZ: "UTC", LC_ALL: "C" });
}

export default function (pi: ExtensionAPI) {
	const sid = (process.env.CLAUDE_CODE_SESSION_ID || process.env.CLAUDE_SESSION_ID || "").trim();
	const dir = (process.env.SESSION_PI_SIDECAR_DIR || "").trim();
	if (!sid || !dir) return; // not a seat: a plain pi, nothing to list
	const file = path.join(dir, `${process.pid}.json`);
	const agent = (process.env.CLAUDE_CODE_AGENT || "").trim();
	const pane = process.env.TMUX_PANE;
	const tmux = pane ? quiet("tmux", ["display", "-p", "-t", pane, "#{session_name}:#{window_id}.#{pane_id}"]) : "";
	const startedAt = Date.now();
	const started = procStart();

	const write = (status: "busy" | "idle") => {
		const now = Date.now();
		const body: Record<string, unknown> = {
			pid: process.pid,
			sessionId: sid,
			cwd: process.cwd(),
			startedAt,
			procStart: started,
			kind: "interactive",
			entrypoint: "pi",
			harness: "pi",
			status,
			updatedAt: now,
			statusUpdatedAt: now,
		};
		if (tmux) body.tmux = tmux;
		if (agent) body.agent = agent; // `session list` names the row by it
		try {
			fs.mkdirSync(dir, { recursive: true });
			const tmp = `${file}.${process.pid}.tmp`;
			fs.writeFileSync(tmp, JSON.stringify(body), { mode: 0o600 });
			fs.renameSync(tmp, file); // a reader never sees half a file
		} catch {
			// A sidecar that cannot be written costs the listing, never the seat.
		}
	};
	const remove = () => {
		try {
			fs.unlinkSync(file);
		} catch {}
	};

	pi.on("session_start", async () => write("idle"));
	pi.on("agent_start", async () => write("busy"));
	pi.on("agent_end", async () => write("idle"));
	pi.on("session_shutdown", async () => remove());
	process.on("exit", remove);
}
