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

// A macro is never declared or imported; a function that shares its name is.
const isMacro = (node, scope) =>
  node?.type === 'CallExpression' &&
  node.callee.type === 'Identifier' &&
  MACROS.has(node.callee.name) &&
  !scope.hasBinding(node.callee.name, true)

export const strykerPlugins = [
  declareValuePlugin(PluginKind.Ignore, 'vue-macros', {
    shouldIgnore(path) {
      const node = path.isVariableDeclarator() ? path.node.init : path.isExpressionStatement() ? path.node.expression : path.node
      return isMacro(node, path.scope) ? REASON : undefined
    },
  }),
]
