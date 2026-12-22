import { readFileSync } from 'node:fs';
import { pin, compare } from './manifest.mjs';

const LIMIT = 4 * 1024 * 1024;
function json(path) {
  const bytes = readFileSync(path);
  if (bytes.length > LIMIT) throw new Error('JSON file exceeds 4 MiB');
  return JSON.parse(bytes.toString('utf8'));
}
try {
  const [command, ...paths] = process.argv.slice(2);
  let result;
  if (command === 'pin' && paths.length === 2) result = pin(json(paths[0]), json(paths[1]));
  else if (command === 'check' && paths.length === 3) {
    result = compare(json(paths[0]), json(paths[1]), json(paths[2]));
    if (result.status !== 'MATCH') process.exitCode = 2;
  } else throw new Error('Usage: node cli.mjs pin SERVER.json TOOLS.json | check LOCK.json SERVER.json TOOLS.json');
  console.log(JSON.stringify(result, null, 2));
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}
