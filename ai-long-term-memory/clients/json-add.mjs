#!/usr/bin/env node
// Additive JSON edit: node json-add.mjs <file> <path.dotted> '<json value or @file>'
// Backs up to <file>.before-memgw-<ts>; refuses if the target key already exists; touches nothing else.
// Writes in place (keeps owner/mode). Prints only key names, never values.
import { readFileSync, writeFileSync, copyFileSync } from 'node:fs';

const [file, dotted, valueJson] = process.argv.slice(2);
const raw = readFileSync(file, 'utf8');
const root = JSON.parse(raw.replace(/^\uFEFF/, '').trim() || '{}'); // empty file = {}
const keys = dotted.split('.');
const last = keys.pop();
let o = root;
for (const k of keys) o = (o[k] ??= {});
if (last in o) { console.log(`exists, left unchanged: ${dotted}`); process.exit(0); }
copyFileSync(file, `${file}.before-memgw-${new Date().toISOString().replace(/[-:]/g, '').slice(0, 15)}`);
o[last] = JSON.parse(valueJson.startsWith('@') ? readFileSync(valueJson.slice(1), 'utf8') : valueJson);
const indent = /\n\t/.test(raw) ? '\t' : 2;
writeFileSync(file, JSON.stringify(root, null, indent) + (raw.endsWith('\n') ? '\n' : ''));
console.log(`added ${dotted} to ${file}`);
