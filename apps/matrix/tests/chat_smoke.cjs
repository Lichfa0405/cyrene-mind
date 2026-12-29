const assert = require('node:assert/strict')
const {readFileSync} = require('node:fs')
const vm = require('node:vm')
class Element {
  constructor(tag) { this.tag = tag; this.children = [] }
  append(node) { node.parent = this; this.children.push(node) }
  replaceChildren() { this.children = [] }
  setAttribute() {}
  querySelector(css) { return this.children.find(n => '.' + n.className === css) }
  remove() { this.parent.children = this.parent.children.filter(n => n !== this) }
  requestSubmit() { this.onsubmit({preventDefault(){}}) }
  set innerHTML(_) { throw Error('Unexpected HTML rendering') }
}
const root = new Element('root')
const window = {}
let enabled = false, code = 200
const calls = []
async function fetch(url, opt) {
  const op = url.split('/').at(-1)
  calls.push([op, opt.body && JSON.parse(opt.body)])
  return {status:code, ok: code === 200, json: async () => ({
    ok:code === 200, enabled, rooms:op === 'new' ? ['a','b'] : ['a'],
    history:[], reply:'<b>plain text</b>'
  })}
}
vm.runInNewContext(readFileSync(__dirname + '/../frontend/chat.js','utf8'), {
  window, fetch, AbortController, crypto:require('node:crypto').webcrypto,
  document:{createElement:tag => new Element(tag)}
})
const tick = () => new Promise(resolve => setImmediate(resolve))
async function main() {
  const close = window.mountChat(root)
  await tick()
  assert.equal(root.children[0].children[3].hidden, true)
  assert.equal(calls.length, 1)
  close()
  enabled = true
  const stop = window.mountChat(root)
  await tick()
  const [top,status,thread,form] = root.children[0].children
  const input = form.children[0]
  const enter = extra => input.onkeydown({key:'Enter', preventDefault(){}, ...extra})
  input.value = '/command'
  enter()
  input.value = '测试'
  enter({isComposing:true})
  enter({shiftKey:true})
  assert.equal(calls.at(-1)[0], 'history')
  enter()
  enter()
  assert.equal(input.disabled, true)
  await tick()
  assert.equal(calls.filter(([op]) => op === 'send').length, 1)
  assert.equal(thread.children[1].children[1].textContent, '<b>plain text</b>')
  assert.equal(input.value, '')
  input.value = 'draft'
  stop.refresh()
  await tick()
  assert.equal(input.value, 'draft')
  await top.children[1].children[1].onclick()
  assert.equal(input.value, '')
  assert.equal(calls.at(-1)[1].room, 'b')
  code = 502
  input.value = 'retry?'
  enter()
  await tick()
  assert.match(status.textContent, /不会自动重发/)
  assert.equal(input.value, 'retry?')
  code = 403
  stop.refresh()
  await tick()
  assert.equal(root.children.length, 0)
  assert.equal(input.value, '')
  console.log('PASS disabled, IME, send, plain text, refresh, switch, failure, revoke')
}
main().catch(e => { console.error(e); process.exitCode = 1 })
