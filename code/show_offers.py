import json
rows = json.load(open(r"C:\Users\edogu\boostar\vast_offers.json"))
rows.sort(key=lambda r: r.get("dph_total", 999))
for r in rows[:8]:
    print(f"{r['dph_total']:.3f}/hr gpu={r.get('gpu_name')} "
          f"disk={r.get('disk_space')}GB net={r.get('inet_down')}Mbps "
          f"id={r['id']}")
