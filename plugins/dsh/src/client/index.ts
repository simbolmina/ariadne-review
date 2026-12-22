/**
 * Ariadne: a right-Sidebar tab. One tab type, one body seat, one title seat,
 * one guide entry, one shortcut. Nothing here is visible to the agent.
 */
import type { Context } from '@deepseek-ai/cordis'
import type { ShortcutCommandId } from '@deepseek-ai/dsh-client-shortcuts/client'
import { AriadneBody, AriadneIcon, AriadneTitle } from './dock.tsx'

export const inject = ['slots', 'sidebarRightTabs', 'sidebarRight']

const ARIADNE_ID = 'dsh-plugin-ariadne'
const ARIADNE_KIND = 'ariadne'
const ARIADNE_COMMAND = 'ariadne.open' as ShortcutCommandId

export function apply(ctx: Context): void {
  ctx.effect(() => ctx.sidebarRightTabs.register({
    id: ARIADNE_ID,
    kind: ARIADNE_KIND,
    priority: 'extension',
    title: () => 'Ariadne',
    guide: [{
      id: 'ariadne',
      commandId: ARIADNE_COMMAND,
      order: 5,
      title: () => 'Ariadne',
      description: () => 'How the modeled parts of this codebase work',
      icon: AriadneIcon,
    }],
  }), 'ariadne: tab type')

  ctx.effect(() => ctx.slots.inject('sidebar.right.pane.tab', () => ctx.slots.register(
    { name: 'sidebar.right.pane.tab', key: ARIADNE_ID },
    AriadneBody,
  )), 'ariadne: tab body')

  ctx.effect(() => ctx.slots.inject('sidebar.right.pane.tab.title', () => ctx.slots.register(
    { name: 'sidebar.right.pane.tab.title', key: ARIADNE_ID },
    AriadneTitle,
  )), 'ariadne: tab title')

  ctx.inject(['shortcuts'], client => {
    client.effect(() => client.shortcuts.register({
      id: ARIADNE_COMMAND,
      label: () => 'Ariadne',
      aliases: ['ariadne', 'model'],
      defaults: {
        'desktop:linux': { code: 'KeyA', modifiers: ['primary', 'alt'] },
        'desktop:macos': { code: 'KeyA', modifiers: ['primary', 'alt'] },
        'desktop:windows': { code: 'KeyA', modifiers: ['primary', 'alt'] },
        'web:linux': { code: 'KeyA', modifiers: ['primary', 'alt'] },
        'web:macos': { code: 'KeyA', modifiers: ['primary', 'alt'] },
        'web:windows': { code: 'KeyA', modifiers: ['primary', 'alt'] },
      },
      regions: ['page', 'editable'],
      modals: [],
      resolve: ({ target: element }) => {
        const target = ctx.sidebarRight.commandTarget(element)
        if (target === undefined) return { status: 'blocked', reason: 'No session' }
        return { status: 'handled', run: () => { ctx.sidebarRight.openTabFromTarget(ARIADNE_KIND, target) } }
      },
    }), 'ariadne: shortcut')
  })
}
