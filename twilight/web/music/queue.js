import {scrollArea,windowFor} from './scroll.js'

// MusicKit stays authoritative. Row identity is the occurrence in a queue,
// not just the song (the same track can occur several times in a playlist).
export function createQueue(n,host,signal,{entry,fillCover,validCover,refresh,changed}) {
  const rowHeight=94
  const pool=new Map(), attempted=new WeakMap()
  const list=scrollArea(n.queueBox,n.queueStrip,signal,scrolled,undefined,settled)
  const opts={signal}
  let playerId='', generation=0, panel='', blocked=false, changing=false, action=null
  let cursor=null, rows=[], more=0, request=null, epoch=0, retries=0, target=-1
  let failedOffset=null, deferred=null
  let timer, artTimer, loadingArt=null, first=null, height=0
  const live=()=>generation && !signal.aborted
  const shown=()=>panel==='queue'
  function notify(text,retry=false) {
    n.queueNotice.hidden=!text
    n.queueMessage.textContent=text
    n.queueRetry.hidden=!retry
  }
  function controls() {
    const shuffle=cursor?.shuffle, repeat=cursor?.repeat
    n.shuffle.disabled=blocked || changing || ![0,1].includes(shuffle)
    n.repeat.disabled=blocked || changing || ![0,1,2].includes(repeat)
    n.shuffle.setAttribute('aria-pressed',String(shuffle===1))
    n.shuffle.setAttribute('aria-label',shuffle===1?'关闭随机播放':'开启随机播放')
    n.repeat.setAttribute('aria-pressed',String(repeat===1 || repeat===2))
    n.repeat.classList.toggle('single',repeat===1)
    n.repeat.setAttribute('aria-label',repeat===2?'列表循环，切换为单曲循环':
      repeat===1?'单曲循环，关闭循环':'开启列表循环')
    n.queueBox.inert=changing
    n.queueRetry.disabled=blocked || changing
  }
  function clear() {
    epoch++
    clearTimeout(timer)
    clearTimeout(artTimer)
    cursor=request=failedOffset=loadingArt=deferred=null
    rows=[]
    target=-1
    retries=more=0
    first=null
    pool.clear()
    list.stop()
    list.resize(0)
    n.queueStrip.replaceChildren()
    n.queueCount.textContent=''
    notify(action?.kind==='jump'?'正在切换歌曲…':'正在读取待播列表…')
  }
  function schedule(ms=110) {
    clearTimeout(artTimer)
    if (shown() && !blocked && !signal.aborted && !loadingArt && !list.dragging)
      artTimer=setTimeout(hydrate,ms)
  }
  async function hydrate() {
    if (!shown() || !live() || blocked || list.dragging || loadingArt || changing) return
    const start=Math.floor(list.top/rowHeight)
    const visible=rows.slice(start,start+8)
    const refs=[...new Set(visible.filter(r=>r.hasCover && !r.cover && (attempted.get(r)||0)<2)
      .map(r=>r.ref))].slice(0,5)
    if (!refs.length) return
    loadingArt=refs
    let reply
    try { reply=await host.call('music.collection',{kind:'thumbs',refs}) }
    catch { /* keep rows interactive while an image is missing */ }
    if (signal.aborted || loadingArt!==refs) return
    loadingArt=null
    for (const row of visible) {
      if (!refs.includes(row.ref)) continue
      const cover=reply?.covers?.[row.ref]
      if (validCover(cover)) row.cover=cover
      else attempted.set(row,(attempted.get(row)||0)+1)
    }
    if (!list.dragging) for (const [index,node] of pool) {
      const row=rows[index]
      if (row?.cover && refs.includes(row.ref)) fillCover(node.firstElementChild,row)
    }
    schedule(reply?.code==='ok'?120:900)
  }
  function paint() {
    if (!shown()) return
    const [from,to]=windowFor(list.top,rows.length,first,rowHeight,1,height)
    first=from
    const recycled=[]
    for (const [i,node] of pool) {
      if (i>=from && i<to) continue
      pool.delete(i)
      recycled.push(node)
    }
    for (let i=from;i<to;i++) {
      const row=rows[i]
      let node=pool.get(i)
      if (!node || node.dataset.slot!==String(row.slot) || node.dataset.ref!==row.ref) {
        node=entry(row,i,node || recycled.pop())
        node.dataset.ref=row.ref
        node.dataset.slot=row.slot
        node.style.top=i*rowHeight+'px'
        pool.set(i,node)
        if (!node.parentNode) n.queueStrip.append(node)
      }
      const current=cursor.position===row.slot
      node.classList.toggle('now',current)
      node.classList.toggle('waiting',row.slot===target)
      node.setAttribute('aria-current',current?'true':'false')
      node.disabled=blocked || current || !row.available
    }
    for (const node of recycled) node.remove()
  }
  function settled() {
    schedule()
    if (failedOffset===null && more && list.top+height+300>=rows.length*rowHeight) void read(more)
  }
  function scrolled() {
    if (!shown() || !cursor) return
    paint()
    if (!list.dragging) settled()
  }
  function present(data,append=false) {
    clearTimeout(timer)
    if (!append) {
      // A shift or shuffle can change every identity without changing length.
      list.stop()
      pool.clear()
      n.queueStrip.replaceChildren()
      first=null
      rows=[]
    }
    cursor=data
    failedOffset=null
    n.queueCount.disabled=true
    const min=append ? more : data.position
    for (const row of data.rows) {
      if (row.type!=='songs' || !Number.isInteger(row.slot) || row.slot<min ||
          row.slot>=(data.total||0) || (rows.length && row.slot<=rows.at(-1).slot)) continue
      rows.push(row)
    }
    more=Number.isSafeInteger(data.more) && data.more>min && data.more<data.total ? data.more : 0
    controls()
    if (!shown()) return
    height=n.queueBox.clientHeight
    if (!append) list.to(0)
    list.resize(rows.length*rowHeight-height+(rows.length*rowHeight>height ? 52 : 0))
    const count=data.total-data.position-1
    n.queueCount.textContent=data.stalled?'后续曲目加载失败':data.extending?'正在续接…':
      count ? '接下来 '+count+' 首' : '已到队尾'
    notify(rows.length?'':'暂无待播歌曲',!rows.length)
    paint()
    schedule()
    if (data.extending || count<=3 && !data.stalled && retries<3) {
      retries++
      if (retries<=5) timer=setTimeout(()=>void read(),retries<3?1400:3500)
    }
  }
  async function read(offset) {
    if (!live() || request || changing) return
    // While a command owns the player, retain one read for this generation.
    // A full refresh supersedes pagination. clear() drops both on replacement.
    if (blocked) {
      if (deferred!==0) deferred=offset || 0
      return
    }
    deferred=null
    clearTimeout(timer)
    const args={kind:'queue',generation}
    if (offset) args.offset=offset
    const version=epoch
    request=args
    let data
    try { data=await host.call('music.collection',args) } catch {}
    if (version!==epoch || !live() || request!==args) return
    request=null
    if (data?.code==='ok' && Number.isInteger(data.position) && data.total>data.position &&
        Array.isArray(data.rows)) {
      if (offset && (cursor?.position!==data.position || cursor?.shuffle!==data.shuffle))
        return read()
      return present(data,!!offset)
    }
    if (++retries<=3) timer=setTimeout(()=>void read(offset),420*retries)
    else if (!rows.length) notify('暂时无法读取待播列表',true)
    else {
      failedOffset=offset || 0
      n.queueCount.textContent='加载失败，轻点重试'
      n.queueCount.disabled=false
    }
  }
  async function change(args) {
    if (!live() || blocked || changing || !cursor) return
    clearTimeout(timer)
    const job=action={generation,...args}
    request=null
    changing=true
    target=job.slot ?? -1
    changed()
    paint()
    let reply
    try { reply=await host.call('music.collection',job) } catch {}
    if (signal.aborted || action!==job) return
    const ok=reply?.code==='ok'
    if (job.kind==='jump') await refresh()
    if (signal.aborted || action!==job) return
    changing=false
    action=null
    target=-1
    changed()
    if (!ok) host.toast(job.kind==='jump'?'未能播放这首歌，已刷新队列':'未能切换播放模式')
    if (!live()) return
    if (job.generation===generation && job.kind==='mode' && ok && reply[job.key]===job.value &&
        Array.isArray(reply.rows) && Number.isInteger(reply.position)) present(reply)
    else void read()
  }
  n.shuffle.addEventListener('click',()=>{
    if (cursor) void change({kind:'mode',key:'shuffle',value:cursor.shuffle?0:1})
  },opts)
  n.repeat.addEventListener('click',()=>{
    if (cursor) void change({kind:'mode',key:'repeat',value:cursor.repeat===0?2:cursor.repeat===2?1:0})
  },opts)
  n.queueCount.addEventListener('click',()=>{
    if (failedOffset!==null) { retries=0; void read(failedOffset) }
  },opts)
  n.queueRetry.addEventListener('click',()=>{ retries=0; void read() },opts)
  n.queueStrip.addEventListener('click',e=>{
    const node=e.target.closest('button[data-slot]')
    if (!node || node.disabled || !shown()) return
    const row=rows[Number(node.dataset.position)]
    if (row?.ref===node.dataset.ref && row.slot===Number(node.dataset.slot))
      void change({kind:'jump',slot:row.slot,ref:row.ref})
  },opts)
  function update(state,next,busy) {
    // Both players expose the same shuffle/repeat controls. Keep their local
    // MusicKit snapshot across panels. Only the visible queue paints rows.
    const id=state.hasTrack && state.length ? state.generation : 0
    // A jump can cross Stopped and several generations within one player.
    // Only a new process invalidates the action itself, including its refresh.
    const replaced=playerId!==(state.playerId || '')
    if (replaced) {
      playerId=state.playerId || ''
      action=null
      changing=false
    }
    const reset=replaced || id!==generation
    const opening=next==='queue' && !shown()
    const closing=shown() && next!=='queue'
    panel=next
    generation=id
    const lockChanged=blocked!==busy
    blocked=busy
    if (reset) clear()
    if (closing) { list.stop(); clearTimeout(timer); clearTimeout(artTimer) }
    controls()
    if (opening && cursor) {
      height=n.queueBox.clientHeight
      list.resize(rows.length*rowHeight-height+(rows.length*rowHeight>height ? 52 : 0))
      paint()
      schedule()
      notify(rows.length?'':'正在读取待播列表…')
    }
    else if (lockChanged && shown() && cursor) {
      paint()
      if (!blocked) schedule()
    }
    if (reset || opening || (closing && !cursor)) void read()
    else if (!blocked && deferred!==null) void read(deferred)
  }
  function resize() {
    if (!shown() || !cursor) return
    height=n.queueBox.clientHeight
    list.resize(rows.length*rowHeight-height+(rows.length*rowHeight>height ? 52 : 0))
    paint()
  }
  signal.addEventListener('abort',clear,{once:true})
  return {update,resize,get changing(){return changing},get jumping(){return action?.kind==='jump'}}
}
