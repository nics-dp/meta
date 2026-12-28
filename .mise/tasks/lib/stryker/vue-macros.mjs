// The Vue compiler hoists the arguments of these macros out of the scope that
// holds Stryker's instrumentation, so a mutant in them breaks the component's
// import (https://github.com/stryker-mutator/stryker-js/issues/6178).
import { PluginKind, declareValuePlugin } from '@stryker-mutator/api/plugin'

const MACROS = new Set(['defineProps', 'withDefaults', 'defineEmits', 'defineModel', 'defineOptions'])
const REASON = 'Vue compiler macro'

const isMacro = (node) =>
  node?.type === 'CallExpression' && node.callee.type === 'Identifier' && MACROS.has(node.callee.name)

export const strykerPlugins = [
  declareValuePlugin(PluginKind.Ignore, 'vue-macros', {
    shouldIgnore(path) {
      const node = path.isVariableDeclarator() ? path.node.init : path.isExpressionStatement() ? path.node.expression : path.node
      return isMacro(node) ? REASON : undefined
    },
  }),
]
