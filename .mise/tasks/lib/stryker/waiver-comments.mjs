// Keeps `mutate:equivalent` waivers out of the code Stryker prints for a
// mutant. That text is part of the name a waiver quotes, and with the comment
// in it the name would change the moment the waiver is written.
import { PluginKind, declareValuePlugin } from '@stryker-mutator/api/plugin'

// A waiver opens its comment or follows another directive's.
const WAIVER = /(?:^|[ \t]*\/\/)[ \t]*mutate:equivalent.*$/

function strip(node) {
  for (const place of ['leadingComments', 'innerComments', 'trailingComments']) {
    if (!node[place]) continue
    for (const comment of node[place]) {
      if (comment.type === 'CommentLine') comment.value = comment.value.replace(WAIVER, () => ((comment.waiver = true), ''))
    }
    node[place] = node[place].filter(({ waiver, value }) => !waiver || value)
  }
}

export const strykerPlugins = [
  declareValuePlugin(PluginKind.Ignore, 'waiver-comments', {
    shouldIgnore(path) {
      if (!path.isProgram()) return
      strip(path.node)
      path.traverse({ enter: ({ node }) => strip(node) })
    },
  }),
]
