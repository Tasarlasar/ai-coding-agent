import { pathToFileURL } from 'node:url';
import path from 'node:path';
export const load = (name) => import(pathToFileURL(path.join(process.env.IDE_JS, name)).href);
