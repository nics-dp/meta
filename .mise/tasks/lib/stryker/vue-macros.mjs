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
const REASON = 'Vue compiler macro'

// A function that shares a macro's name is declared, or imported from elsewhere.
function isMacro(node, scope) {
  if (node?.type !== 'CallExpression' || !MACROS.has(node.callee.name)) return false
  const binding = scope.getBinding(node.callee.name)
  return !binding || binding.path.parent.source?.value === 'vue'
}

export const strykerPlugins = [
  declareValuePlugin(PluginKind.Ignore, 'vue-macros', {
    shouldIgnore(path) {
      const node = path.isVariableDeclarator() ? path.node.init : path.isExpressionStatement() ? path.node.expression : path.node
      return isMacro(node, path.scope) ? REASON : undefined
    },
  }),
]
