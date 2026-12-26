
export function handleRoute(ctx) {
  const hash = window.location.hash || '#/server';
  if (hash === '#/chat') {
    ctx.chatVisited = true;
  }
  ctx.currentRoute = hash;
}
