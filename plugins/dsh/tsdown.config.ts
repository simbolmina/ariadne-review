/**
 * Shared DSH client-bundle preset, resolved from the checkout at build time.
 * `scripts/build.mjs` passes DSH_CHECKOUT; the sibling-checkout default keeps
 * a fresh clone buildable without editing this file.
 */
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const here = dirname(fileURLToPath(import.meta.url))
const dsh = resolve(process.env.DSH_CHECKOUT ?? process.env.DSH_ROOT ?? resolve(here, '../../deepseek-harness'))
const preset = resolve(dsh, 'packages/client/tsdown.client.ts')

const { clientBundle } = await import(preset)

export default clientBundle(here, ['src/index.ts'])
