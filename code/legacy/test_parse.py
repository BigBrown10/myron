import sys
sys.path.insert(0, 'C:/Users/edogu/myron/code')
import batch_v3

raw = """```diff
--- a/src/werkzeug/datastructures/multidict.py
+++ b/src/werkzeug/datastructures/multidict.py
@@ -133,6 +133,10 @@ class MultiDict(MutableMapping[str, t.Any]):

     def _from_builtin(self, key: str, value: t.Any) -> None:
+        # Preserve bytes values as-is, do not convert to list of ints
+        if isinstance(value, bytes):
+            self._list[key].append(value)
+            ret
```"""

result = batch_v3.parse_diff(raw)
print("PARSED LENGTH:", len(result))
print(repr(result[:300]))