(async () => {
  const listo = () => location.replace("/");
  setTimeout(listo, 3000);
  try { localStorage.clear(); sessionStorage.clear(); } catch { /* sin almacenamiento */ }
  try { for (const b of await indexedDB.databases()) indexedDB.deleteDatabase(b.name); } catch { /* nada que borrar */ }
  try { for (const c of await caches.keys()) await caches.delete(c); } catch { /* solo existe con HTTPS */ }
  try { for (const s of await navigator.serviceWorker.getRegistrations()) await s.unregister(); } catch { /* igual */ }
  listo();
})();