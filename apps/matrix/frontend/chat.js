// No durable client state. History belongs to the standalone host.
window.mountChat = function mountChat(root) {
  const controller = new AbortController()
  let active = true
  let room = null
  let busy = false
  const controls = []
  const add = (parent, tag, style, text = '') => {
    const node = document.createElement(tag)
    node.className = style
    node.textContent = text
    parent.append(node)
    return node
  }
  const panel = add(root, 'article', 'card chat-panel')
  const top = add(panel, 'div', 'row')
  add(top, 'h2', '', '与昔涟对话')
  const toolbar = add(top, 'div', 'chat-tools')
  const status = add(panel, 'p', 'chat-status', '正在检查独立聊天入口…')
  status.setAttribute('role', 'status')
  const thread = add(panel, 'div', 'chat-thread')
  thread.setAttribute('role', 'log')
  const form = add(panel, 'form', 'chat-composer')
  form.hidden = true
  const input = add(form, 'textarea', '')
  input.placeholder = '输入消息，Enter 发送，Shift + Enter 换行'
  input.setAttribute('aria-label', '消息')
  input.autocomplete = 'off'
  input.maxLength = 8192
  input.rows = 3
  const actions = add(form, 'div', 'row')
  add(actions, 'small', '', '发送会调用宿主模型，可能保存记忆和使用工具。')
  const submit = add(actions, 'button', 'btn', '发送')
  submit.type = 'submit'
  controls.push(input, submit)
  const stop = () => {
    active = false
    controller.abort()
    input.value = ''
    thread.replaceChildren()
    root.replaceChildren()
  }
  function lock(value) {
    busy = value
    for (const element of controls) element.disabled = value
  }
  function line(role, content) {
    const row = add(thread, 'div', role === 'user' ? 'chat-user' : 'chat-assistant')
    add(row, 'small', '', role === 'user' ? '我' : '昔涟')
    add(row, 'div', 'chat-bubble', content)
    thread.scrollTop = thread.scrollHeight
  }
  async function api(op, payload) {
    const r = await fetch('/matrix/api/chat/' + op, {
      method: payload ? 'POST' : 'GET',
      headers: payload ? {'Content-Type': 'application/json'} : {},
      body: payload ? JSON.stringify(payload) : undefined,
      cache: 'no-store', credentials: 'same-origin', redirect: 'error',
      signal: controller.signal
    })
    if (r.status === 401 || r.status === 403) {
      stop()
      root.textContent = '聊天授权不可用。请重新登录或联系宿主管理者。'
      if (r.status === 401) location.reload()
      throw Error('revoked')
    }
    const data = await r.json()
    if (!active || !r.ok || data.ok !== true) throw Error(data.error || 'unavailable')
    return data
  }
  async function task(message, work, fail) {
    if (busy || !active) return
    lock(true)
    status.textContent = message
    try { await work() }
    catch (err) {
      if (active) status.textContent = err.message === 'room_limit'
        ? '会话数达到上限，请选择已有会话。' : fail
    } finally {
      if (active) {
        lock(false)
        if (!room) submit.disabled = true
      }
    }
  }
  const select = add(toolbar, 'select', '')
  select.setAttribute('aria-label', '切换会话')
  const fresh = add(toolbar, 'button', 'link', '新会话')
  const sync = add(toolbar, 'button', 'link', '刷新记录')
  toolbar.hidden = true
  controls.push(select, fresh, sync)
  const hint = '最多显示最近 32 条。各会话共享本人的长期记忆，切换时不会保留草稿。'
  async function history() {
    const id = select.value
    if (id !== room) input.value = ''
    room = null
    thread.replaceChildren()
    const result = await api('history', {room: id})
    room = id
    for (const row of result.history) line(row.role, row.content)
    if (!result.history.length) add(thread, 'p', 'chat-empty', '这里还没有消息，今天想聊点什么？')
    status.textContent = hint
  }
  async function rooms(op) {
    const result = await api(op, {})
    select.replaceChildren()
    result.rooms.forEach((id, i) => {
      add(select, 'option', '', '会话 ' + (i + 1)).value = id
    })
    select.value = result.rooms.at(-1)
    toolbar.hidden = form.hidden = false
    await history()
  }
  const loadFail = '暂时无法读取会话，请检查 Memory 宿主及授权后刷新。'
  select.onchange = sync.onclick = () => task('正在读取…', history, loadFail)
  fresh.onclick = () => task('正在新建会话…', () => rooms('new'), loadFail)
  input.onkeydown = e => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault()
      if (!busy && room) form.requestSubmit()
    }
  }
  form.onsubmit = e => {
    e.preventDefault()
    const text = input.value.trim()
    if (busy || !room || !text) return
    if (text.startsWith('/')) {
      status.textContent = '此入口只发送普通消息，暂不支持斜杠命令。'
      return
    }
    const request_id = Array.from(crypto.getRandomValues(new Uint8Array(16)),
      n => n.toString(16).padStart(2, '0')).join('')
    task('正在等待昔涟回复…', async () => {
      const result = await api('send', {room, text, request_id})
      thread.querySelector('.chat-empty')?.remove()
      line('user', text)
      line('assistant', result.reply)
      while (thread.children.length > 32) thread.firstChild.remove()
      input.value = ''
      status.textContent = hint
    }, '未确认发送结果。请先刷新记录核对，系统不会自动重发。')
  }
  task('正在检查独立聊天入口…', async () => {
    const result = await api('status')
    if (!result.enabled) {
      status.textContent = '当前仅开放只读面板。独立聊天需要管理员单独连接 Memory 宿主。'
      add(thread, 'p', 'chat-empty', '聊天暂未启用')
      return
    }
    await rooms('rooms')
  }, loadFail)
  stop.refresh = () => { if (room) sync.onclick()
    else if (!busy) { stop(); return false }
    return true
  }
  return stop
}
