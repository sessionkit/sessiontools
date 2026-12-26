/**
 * pager.ts: mail wakes a pi seat (sessiontools, pi seats packet 4).
 *
 * Runs `$SESSIONTOOLS_PYTHON -m sessiontools.pi.waker` as its child for the
 * life of the session. Each JSON line the waker prints, {"kind", "ids",
 * "text"}, is one page, and its text names each mail by Message-ID, sender
 * and Subject. Idle, a page goes to the model at once as a user message.
 * Busy, it waits; at agent_end every waiting page goes as ONE message, so
 * mail that lands mid-turn runs next, once, never a turn a page.
 *
 * Nothing outlives pi: the waker's stdin is a pipe from pi, and when it
 * closes (a quit, or a SIGKILL) the waker kills its pager and exits. The
 * child is also killed at session_shutdown. The waker's stderr goes to
 * $SESSION_PI_PAGER_LOG (the launcher sets it, under the session's folder),
 * else nowhere.
 *
 * Deafness is announced, never silent. A waker that ends unasked is started
 * again after each wait in $SESSION_PI_WAKER_BACKOFF_MS (milliseconds, comma
 * separated; 1000,5000,30000 by default); one that ran a minute or more
 * starts the count afresh. When the waits are spent, the seat is told once,
 * with the exit code, that mail will not wake it now.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { spawn, type ChildProcess } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";

const HEALTHY_MS = 60_000; // a waker that ran this long starts the count afresh

export default function (pi: ExtensionAPI) {
	const sid = (process.env.CLAUDE_CODE_SESSION_ID || process.env.CLAUDE_SESSION_ID || "").trim();
	if (!sid) return; // not a seat: no box to wake it by
	const python = process.env.SESSIONTOOLS_PYTHON || "python3";
	const logPath = process.env.SESSION_PI_PAGER_LOG;
	if (logPath) {
		try {
			fs.mkdirSync(path.dirname(logPath), { recursive: true });
		} catch {}
	}
	const backoff = (process.env.SESSION_PI_WAKER_BACKOFF_MS || "1000,5000,30000")
		.split(",")
		.map((x) => Number(x.trim()))
		.filter((n) => Number.isFinite(n) && n >= 0);
	const note = (line: string) => {
		if (logPath) {
			try {
				fs.appendFileSync(logPath, `${new Date().toISOString()} ${line}\n`);
			} catch {}
		}
	};

	let child: ChildProcess | undefined;
	let busy = false;
	let waiting: string[] = [];
	let stopping = false; // asked to stop: an exit now is not a fault
	let restarts = 0; // unasked exits in a row
	let timer: ReturnType<typeof setTimeout> | undefined;

	const send = (text: string) => {
		try {
			// followUp: a turn when idle; queued behind the turn when not.
			pi.sendUserMessage(text, { deliverAs: "followUp" });
			note(`delivered ${text.split("\n", 1)[0]}`);
		} catch (e) {
			note(`refused: ${String(e)}`);
		}
	};
	const page = (text: string) => {
		if (busy) {
			waiting.push(text);
			note(`waiting (${waiting.length}) while busy`);
		} else {
			send(text);
		}
	};
	const flush = () => {
		if (waiting.length === 0) return;
		const text = waiting.join("\n\n");
		waiting = [];
		send(text);
	};

	const start = () => {
		if (child || stopping) return;
		let err: number | "ignore" = "ignore";
		if (logPath) {
			try {
				err = fs.openSync(logPath, "a");
			} catch {}
		}
		const began = Date.now();
		const me = spawn(python, ["-m", "sessiontools.pi.waker"], { stdio: ["pipe", "pipe", err] });
		child = me;
		if (typeof err === "number") fs.closeSync(err); // the child holds its own copy
		me.on("error", (e) => note(`waker did not start: ${String(e)}`));
		note(`waker started, pid ${me.pid}`);
		let buf = "";
		me.stdout!.on("data", (d: Buffer) => {
			buf += d.toString("utf8");
			let i: number;
			while ((i = buf.indexOf("\n")) >= 0) {
				const line = buf.slice(0, i);
				buf = buf.slice(i + 1);
				if (!line.trim()) continue;
				try {
					const m = JSON.parse(line);
					if (typeof m.text === "string" && m.text) page(m.text);
				} catch {
					note(`waker line not JSON: ${line.slice(0, 200)}`);
				}
			}
		});
		me.on("close", (code, signal) => {
			const how = String(code ?? signal);
			note(`waker exited (${how})`);
			if (child === me) child = undefined;
			if (stopping) return;
			if (Date.now() - began >= HEALTHY_MS) restarts = 0;
			if (restarts < backoff.length) {
				const wait = backoff[restarts++];
				note(`waker restart ${restarts} of ${backoff.length} in ${wait} ms`);
				timer = setTimeout(() => {
					timer = undefined;
					start();
				}, wait);
				return;
			}
			note("waker given up: the seat is told");
			page(
				`Your mail waker stopped (exit ${how}) and did not come back after ` +
					`${backoff.length} restarts: mail will not wake you now. ` +
					"Read mail by hand: message list --unread" +
					(logPath ? `. Its log: ${logPath}` : ""),
			);
		});
	};
	const stop = () => {
		stopping = true;
		if (timer) clearTimeout(timer);
		timer = undefined;
		if (!child) return;
		try {
			child.stdin?.end();
		} catch {}
		child.kill();
		child = undefined;
	};

	pi.on("session_start", async () => start());
	pi.on("agent_start", async () => {
		busy = true;
	});
	pi.on("agent_end", async () => {
		busy = false;
		setImmediate(flush); // after pi has finished ending the turn
	});
	pi.on("session_shutdown", async () => stop());
	process.on("exit", stop);
}
