// Vue's compiler macros. The compiler only finds a call that stands on its own,
// and hoists the arguments of most out of the scope that holds Stryker's
// instrumentation, so a mutant in or around one breaks the component's import
// (https://github.com/stryker-mutator/stryker-js/issues/6178).
import { PluginKind, declareValuePlugin } from '@stryker-mutator/api/plugin'

const MACROS = new Set([
  'defineProps',
  'withDefaults',
  'defineEmits',
  'defineModel',
  'defineOptions',
  'defineSlots',
  'defineExpose',
])
// A `Stryker disable` comment can give any reason, so the atom makes one up for
// each run, and site-log.mjs takes no other for a macro's.
const REASON = process.env.STRYKER_MACRO_REASON

// A function that shares a macro's name is declared, or imported from elsewhere
// or under another name.
function isMacro(node, scope) {
  if (node?.type !== 'CallExpression' || !MACROS.has(node.callee.name)) return false
  const binding = scope.getBinding(node.callee.name)
  if (!binding) return true
  const { imported } = binding.path.node
  return binding.path.parent.source?.value === 'vue' && (imported?.name ?? imported?.value) === node.callee.name
}

export const strykerPlugins = [
  declareValuePlugin(PluginKind.Ignore, 'vue-macros', {
    shouldIgnore(path) {
      const node = path.isVariableDeclarator() ? path.node.init : path.isExpressionStatement() ? path.node.expression : path.node
      return isMacro(node, path.scope) ? REASON : undefined
    },
  }),
]
