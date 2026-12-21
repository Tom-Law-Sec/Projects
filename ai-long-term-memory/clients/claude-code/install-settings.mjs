#!/usr/bin/env node
// Additive merge of memgw hooks + deny rules into a Claude Code settings.json.
// usage: node install-settings.mjs <settings.json> <node-cmd> <hook-script-path>
// Backs up to <file>.before-memgw-<timestamp>; never removes or alters existing entries.
import { readFileSync, writeFileSync, copyFileSync, existsSync } from 'node:fs';

const [file, nodeCmd, hook] = process.argv.slice(2);
const DENY = [
  'Read(/etc/memgw/secrets.env)', 'Edit(/etc/memgw/secrets.env)', 'Read(/etc/memgw/clients/**)',
  'Read(**/.env)', 'Edit(**/.env)',
  'Bash(cat /etc/memgw/*)', 'Bash(less /etc/memgw/*)', 'Bash(head /etc/memgw/*)', 'Bash(tail /etc/memgw/*)',
  'Bash(grep * /etc/memgw/*)', 'Bash(sudo cat *)',
];
const q = (s) => (/\s/.test(s) ? `"${s}"` : s);
const EVENTS = { SessionStart: 'session-start', UserPromptSubmit: 'capture', Stop: 'capture', SessionEnd: 'session-end' };

const s = existsSync(file) ? JSON.parse(readFileSync(file, 'utf8').replace(/^﻿/, '')) : {};
if (existsSync(file)) copyFileSync(file, `${file}.before-memgw-${new Date().toISOString().replace(/[-:]/g, '').slice(0, 15)}`);

s.hooks ??= {};
for (const [ev, sub] of Object.entries(EVENTS)) {
  const command = `${q(nodeCmd)} ${q(hook)} ${sub}`;
  const arr = (s.hooks[ev] ??= []);
  if (!arr.some((g) => g.hooks?.some((h) => h.command === command)))
    arr.push({ hooks: [{ type: 'command', command, timeout: 5 }] });
}
s.permissions ??= {};
s.permissions.deny ??= [];
for (const d of DENY) if (!s.permissions.deny.includes(d)) s.permissions.deny.push(d);

writeFileSync(file, JSON.stringify(s, null, 2) + '\n');
console.log('updated', file);
