# Patch inspection only — not written to disk.
import ast
src=open('aira_gtk/settings.py',encoding='utf-8').read()
m=ast.parse(src)
for node in ast.walk(m):
    if isinstance(node,ast.FunctionDef) and node.name=='_show_panel_page':
        print('def _show_panel_page at',node.lineno)
        for child in ast.walk(node):
            if isinstance(child,ast.If):
                print('  if at',child.lineno,ast.dump(child.test)[:100])
