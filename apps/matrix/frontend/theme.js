// Loaded before the dashboard so restoring an appearance never remounts a view.
;(() => {
  const key = 'cyrene.matrix.appearance.v1'
  const presets = [
    ['昔涟','#b76ca6'], ['紫藤','#7757d6'], ['湖蓝','#397ecd'],
    ['松绿','#218678'], ['琥珀','#ca812b'], ['玫瑰','#cc526d']
  ]
  const modes = [['跟随系统','auto'], ['浅色','light'], ['深色','dark']]
  const defaults = { mode:'auto', color:presets[0][1] }
  const root = document.documentElement
  const system = window.matchMedia('(prefers-color-scheme: dark)')
  let prefs = defaults
  let saved = true
  try {
    const value = JSON.parse(localStorage.getItem(key))
    if (modes.some(([,m]) => m === value?.mode) && typeof value.color === 'string' &&
        /^#[a-f0-9]{6}$/i.test(value.color)) {
      prefs = {mode:value.mode, color:value.color.toLowerCase()}
    }
  } catch { saved = false }

  function luminance(rgb) {
    const channels = rgb.map(n => n / 255).map(c => c <= .04045 ? c/12.92 : ((c+.055)/1.055)**2.4)
    return .2126*channels[0] + .7152*channels[1] + .0722*channels[2]
  }
  function mix(rgb, target, amount) {
    return rgb.map((n,i) => Math.round(n*(1-amount) + target[i]*amount))
  }
  function apply() {
    const dark = prefs.mode === 'auto' ? system.matches : prefs.mode === 'dark'
    root.dataset.mode = dark ? 'dark' : 'light'
    const base = prefs.color.slice(1).match(/../g).map(x => parseInt(x,16))
    const surface = dark ? [34,35,49] : [255,255,255]
    const tint = mix(surface,base,.1)
    const target = dark ? [255,255,255] : [0,0,0]
    let accent = base
    // Ensure legible labels even with a nearly black or white custom color.
    for (let step=1; step<=20; step++) {
      const a = luminance(accent)+.05, b = luminance(tint)+.05
      if (dark ? a/b >= 5 : b/a >= 5) break
      accent = mix(base,target,step/20)
    }
    root.style.setProperty('--accent','rgb('+accent.join(',')+')')
    root.style.setProperty('--tint','rgb('+tint.join(',')+')')
    const lightRatio = 1.05/(luminance(accent)+.05)
    const darkRatio = (luminance(accent)+.05)/(luminance([21,21,33])+.05)
    root.style.setProperty('--on-accent',darkRatio > lightRatio ? '#151521' : '#ffffff')
    root.style.setProperty('--picker-color',prefs.color)
  }
  apply()
  system.addEventListener('change',apply)
  document.addEventListener('DOMContentLoaded', () => {
    const get = id => document.getElementById(id)
    const panel = get('appearance-panel')
    const picker = get('theme-picker')
    const buttons = []
    function display() {
      if (picker.value !== prefs.color) picker.value = prefs.color
      get('theme-hex').textContent = prefs.color.toUpperCase()
      get('theme-note').textContent = saved
        ? '色块显示原色，按钮和文字会自动调整对比度。偏好仅保存在此浏览器。'
        : '浏览器无法保存偏好，当前设置仅本页有效。'
      for (const [button,field,value] of buttons)
        button.setAttribute('aria-pressed',String(prefs[field] === value))
    }
    function persist() {
      try { localStorage.setItem(key,JSON.stringify(prefs)); saved = true }
      catch { saved = false }
      display()
    }
    function update(next) {
      prefs = next
      apply()
      persist()
    }
    for (const [field,options] of [['mode',modes],['color',presets]]) {
      for (const [label,value] of options) {
        const button = document.createElement('button')
        if (field === 'color') {
          const dot = document.createElement('i')
          dot.style.backgroundColor = value
          button.append(dot)
        }
        button.append(label)
        button.onclick = () => update({...prefs,[field]:value})
        get('theme-'+field+'s').append(button)
        buttons.push([button,field,value])
      }
    }
    const trigger = get('appearance')
    trigger.onclick = () => {
      panel.showModal()
      trigger.setAttribute('aria-expanded','true')
    }
    panel.onclose = () => trigger.setAttribute('aria-expanded','false')
    get('theme-close').onclick = get('theme-done').onclick = () => panel.close()
    get('theme-reset').onclick = () => update(defaults)
    picker.oninput = () => {
      if (!/^#[a-f0-9]{6}$/i.test(picker.value)) return
      prefs = {...prefs,color:picker.value.toLowerCase()}
      apply()
      display()
    }
    picker.onchange = () => { picker.oninput(); persist() }
    display()
  })
})()
