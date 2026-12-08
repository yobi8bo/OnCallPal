import MarkdownIt from 'markdown-it'

const markdown = new MarkdownIt({ html: false, breaks: true })

markdown.renderer.rules.table_open = () => '<div class="markdown-table"><table>\n'
markdown.renderer.rules.table_close = () => '</table></div>\n'

export function renderReportMarkdown(source: string) {
  const env = {}
  const tokens = markdown.parse(source, env)
  const first = tokens[0]
  // An explicit Markdown fence around the whole reply is a wrapper from the model.
  if (tokens.length === 1 && first.type === 'fence' && /^(markdown|md)$/i.test(first.info.trim())) {
    return markdown.render(first.content)
  }
  return markdown.renderer.render(tokens, markdown.options, env)
}
