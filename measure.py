#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
项目评分大师 · 确定性测量脚本 measure.py  (v1.2 · 全栈/多语言共性修复)
作者 Aiten·司明 ｜ 配套 评分引擎.md / standards/ ｜ rednoteID:969819258

v1.2（全栈项目实测暴露的 5 类共性修复，逐类横扫而非单点补丁）：
  ① 语言覆盖盲区：ts 模式只收 .ts/.tsx，72 个 .vue(1.6 万行)整层蒸发 → ts 覆盖
     .ts/.tsx/.vue/.js/.jsx(.vue 抽 <script> 块做 grep 指标，cloc 原生认 Vue；同 stem
     .ts+.js 共存弃 .js=编译产物)。cloc 语言白名单同病(Vuejs Component 被静默丢行)→
     废白名单收全部非 SUM 行。另新增 uncovered_source 盲区探测：仓内有未被 --lang
     覆盖的源码扩展名(≥5 文件)即输出警告，杜绝"半个系统没测却无人知道"。
  ② 口径污染：jscpd 把 src/test 扫进重复率分母(实测 8.48% vs 净生产码 6.37%)→
     生产文件镜像到 /tmp 再扫(02 §⑥ 只扫生产码死规则)。⚠ 不用 --ignore 旗标:被测机
     的 jscpd 可能是 cpd(Rust 重写)变体,实测 cpd 5.0.4 无 --ignore、加了直接报错退出
     (与 grep→ugrep 同类工具变体坑)——镜像法对任何变体免疫。
  ③ 布局假设：jscpd 模块根只认 Maven /src/(main|test)/，非 Maven 布局退化成逐文件扫
     (跨文件克隆全漏)→ 改 /src/ 前缀分组、无 /src/ 退仓根；structure.top 按 /src/main/
     截取对非 Maven 文件泄露绝对路径 → 一律 repo 相对路径。
  ④ 一致性 TS 退路缺失：此前 ts 只回"去用 madge"，而 madge 实测会崩(Babel Flow 解析
     TS 泛型 crash、.vue 不解析)→ 内置 TS/Vue 文件级 import 图 SCC(静态/动态 import
     + @/→src 别名 + 相对路径，02 §⑦ 主路径同法，与 java 包级共用 Tarjan)。
  ⑤ ship 证据过宽+过浅：package.json 无条件算证据(Web 应用误报)、只查仓根
     (backend/Dockerfile 漏判)、'.xcodeproj' 字面匹配永不命中 → 证据分 strong/weak
     两级、查到 3 层深、'*.xcodeproj' 通配；package.json 须含 version 且非 private
     才入 weak，weak 由执行体按 00 §4 交付类型裁定。
  ⑥ 新增只读自证快照(流程加固)：--snapshot 开测前记全仓文件清单+mtime 基线,
     --snapshot-verify 收尾对账输出 PASS/FAIL——把"我承诺只读"变成"我证明只读",
     结果进强制审计字段(评分引擎 交互流程 步骤 4/8)。

v1.1（实测暴露的测试统计修复）：
  旧版先收生产文件再"从 test 里剔除已在 prod 里的"——方向反了：TS/Py/Go 的 prod_glob
  天然含同目录测试文件（src/**/*.test.ts、test_*.py、*_test.go），导致测试全被算进
  生产码、test_files 恒 0。另 TS 旧 test_glob 用了 `{test,spec}` 花括号写法（Python
  glob 不支持，0 命中）。修复 = 并集后按 02 §② 口径统一分类（is_test_file）。

为什么存在（实测教训）：
  1) 目标机 grep 常被别名成 ugrep：`grep -rhE "a|b" 多目录` 会**静默返回 0** →
     批量计数全废（实测 enum/switch/catch 数全成 0，明知有 Vehicle.State 却数出 0）。
  2) jscpd 不加 `--format java` 找到「0 (0 formats) files」；多目录位置参数又归 0 →
     必须逐模块跑再聚合。
  3) jdeps 需完整编译（= 第一铁律禁止的构建写操作）+ classpath 才能解析 →
     只读根本跑不通 → 一致性维改「源码 import 包环检测」(本脚本实现)。
把这些坑一次性封进确定性 python（跨平台·可复现）→ 两个智能体跑同一份脚本得同样的数，
堵死「换个 AI 跑就飘分」。

⛔ 只读：本脚本只读被测项目，绝不写其中任何文件；唯一输出 = stdout 的 JSON。

用法：
  python3 measure.py <repo_path> [--lang java]
      [--prod-glob '**/src/main/java/**/*.java']  (可多次；缺省按 --lang 推断)
      [--test-glob '**/src/test/**/*']            (可多次)
      [--ns org.opentcs]                          (内部命名空间前缀；缺省自动探测)
      [--no-jscpd]                                (跳过 jscpd 直接走退化代理)

输出 JSON 字段对应评分引擎 STEP 2/4/5 的原子信号；goodness 仅为便利预算，
公式/常数仍以 standards/00、02 为唯一真源（本脚本不出总分/段位）。
"""
import os, re, sys, json, glob, shutil, hashlib, subprocess, argparse, collections

# ── 各语言坏味/声明模式（standards/02 §①③ 单一真源的可执行化） ──────────────
LANG = {
    "java": {
        "ext": [".java"],
        "prod_glob": "**/src/main/**/*.java",
        "test_glob": ["**/src/test/**/*.java"],
        "decl": r'\b(?:private|public|protected|final|static|[A-Za-z_]\w*(?:<[^>]*>)?)\s+(?:final\s+)?[A-Za-z_]\w*(?:<[^>]*>)?(?:\[\])?\s+([a-z_]\w*)\s*[=;,)]',
        "empty_catch": r'catch\s*\([^)]*\)\s*\{\s*\}',
        "broad_catch": r'catch\s*\(\s*(?:Exception|Throwable|RuntimeException)\b',
        "swallow": r'printStackTrace',
        "total_catch": r'\bcatch\s*\(',
        "enum": r'\benum\s+\w+',
        "switch": r'\bswitch\s*\(',
        "case": r'\bcase\s+[\w."\']+\s*(?:->|:)',
        "import": r'^\s*import\s+(?:static\s+)?([\w.]+)\s*;',
        "pkg": r'^\s*package\s+([\w.]+)\s*;',
    },
    # 其余语言坏味模式（02 §③）：执行体按主语言选；此处给核心几种，缺省退 java
    "ts": {"ext": [".ts", ".tsx", ".vue", ".js", ".jsx"],   # v1.2:+.vue/.js/.jsx(Vue/混合仓盲区)
           "prod_glob": ["**/src/**/*.ts", "**/src/**/*.tsx", "**/src/**/*.vue",
                         "**/src/**/*.js", "**/src/**/*.jsx"],
           "test_glob": ["**/*.test.ts*", "**/*.spec.ts*", "**/*.test.js*", "**/*.spec.js*",
                         "**/__tests__/**/*"],
           "decl": r'\b(?:const|let|var|function)\s+([a-z_]\w*)', "empty_catch": r'catch\s*\([^)]*\)\s*\{\s*\}',
           "broad_catch": r'catch\s*\(\s*\w+\s*:\s*any', "swallow": r'\.catch\s*\(\s*\(\s*\)\s*=>\s*\{\s*\}\s*\)',
           "total_catch": r'\bcatch\b', "enum": r'\benum\s+\w+', "switch": r'\bswitch\s*\(',
           "case": r'\bcase\s+', "import": r'', "pkg": r''},
    "py": {"ext": [".py"], "prod_glob": "**/*.py",
           "test_glob": ["**/test_*.py", "**/*_test.py", "**/tests/**/*.py"],
           "decl": r'\b([a-z_]\w*)\s*=', "empty_catch": r'except[^:]*:\s*pass',
           "broad_catch": r'except\s*:', "swallow": r'except\s+Exception\s*:\s*pass',
           "total_catch": r'\bexcept\b', "enum": r'\bclass\s+\w+\(Enum\)', "switch": r'\bmatch\s+',
           "case": r'\bcase\s+', "import": r'', "pkg": r''},
    "go": {"ext": [".go"], "prod_glob": "**/*.go", "test_glob": ["**/*_test.go"],
           "decl": r'\b(?:var|:=)\s*([a-z_]\w*)', "empty_catch": r'if\s+err\s*!=\s*nil\s*\{\s*\}',
           "broad_catch": r'_\s*=\s*err', "swallow": r'\bpanic\(', "total_catch": r'if\s+err\s*!=\s*nil',
           "enum": r'\biota\b', "switch": r'\bswitch\b', "case": r'\bcase\s+', "import": r'', "pkg": r''},
}
NAME_EXEMPT = {'id','ok','db','io','vo','dto','ip','os','ui'}
WEAK = re.compile(r'^(tmp|temp|obj|str|arr|foo|bar|aa+|xx+|data\d+|val\d+)$')
ONE_OK = {'i','j','k','e','x'}
# license/版权头模板（02 §④：REUSE/SPDX 头会灌水注释比，剔除）
LICENSE_LINE = re.compile(r'SPDX-License-Identifier|SPDX-FileCopyright|Copyright\s*\(c\)|This file is part of|Licensed under', re.I)

# 噪音目录（体量/质量一律排除）— 通用升维：不止 build，含生成码/vendored/依赖
NOISE_DIRS = ('/build/','/node_modules/','/.git/','/dist/','/out/','/target/','/vendor/','/third_party/',
              '/generated/','/__generated__/','/.gradle/','/.next/','/coverage/','/migrations/')
# 生成码指纹（文件名 + 头部"DO NOT EDIT"标记）— 任何 codegen 项目都该排除
GEN_NAME = re.compile(r'\.(pb|g)\.(go|dart|py|cc|h)$|_pb2(_grpc)?\.py$|\.generated\.|\.g\.dart$|\.designer\.cs$|_pb\.|\.pb\.go$')
GEN_HEADER = re.compile(r'(DO NOT EDIT|@generated|Code generated by|Auto-?generated|machine generated|<auto-generated)', re.I)
# 测试文件统一分类（02 §② 口径：路径含 /test/ /tests/ /__tests__/，或文件名匹配
# *Test.* / *Spec.* / *_test.* / *.test.* / *.spec.* / test_*.py）——生产码 = 非测试，方向不可反
TEST_PATH_RE = re.compile(r'/(tests?|__tests__)/')
TEST_NAME_RE = re.compile(r'^test_|(?:Test|Spec|_test|\.test|\.spec)\.[^./]+$')
def is_test_file(p):
    n = p.replace(os.sep, '/')
    return bool(TEST_PATH_RE.search(n) or TEST_NAME_RE.search(n.rsplit('/', 1)[-1]))

# .vue SFC（v1.2）：grep 指标只看 <script> 块(模板/样式会污染 decl/catch/enum 计数)；
# cloc/物理行/结构维仍用全文件
VUE_SCRIPT = re.compile(r'<script[^>]*>(.*?)</script>', re.S)
def code_text(p):
    t = open(p, encoding='utf-8', errors='ignore').read()
    return '\n'.join(VUE_SCRIPT.findall(t)) if p.endswith('.vue') else t

def drop_compiled_js(files):
    """同 stem 的 .ts/.tsx 与 .js/.jsx 共存 → .js 视为编译产物剔除(防双算，v1.2)。"""
    stems = {os.path.splitext(p)[0] for p in files if p.endswith(('.ts', '.tsx'))}
    return [p for p in files if not (p.endswith(('.js', '.jsx')) and os.path.splitext(p)[0] in stems)]

# 盲区探测(v1.2)：仓内存在未被本次 --lang 覆盖的源码扩展名 → 输出警告，防"半个系统没测却无人知道"
SOURCE_EXTS = {'.java','.kt','.kts','.ts','.tsx','.js','.jsx','.mjs','.vue','.svelte','.py','.go',
               '.rs','.rb','.php','.cs','.c','.h','.cc','.cpp','.hpp','.swift','.m','.mm','.scala',
               '.dart','.lua','.ex','.exs','.clj','.hs','.zig'}
def uncovered_source(repo, covered_exts):
    cnt = collections.Counter()
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if '/'+d+'/' not in NOISE_DIRS and d != '.git']
        for fn in files:
            e = os.path.splitext(fn)[1].lower()
            if e in SOURCE_EXTS and e not in covered_exts and not is_test_file(os.path.join(root, fn)):
                cnt[e] += 1
    return {e: n for e, n in cnt.most_common() if n >= 5}

# 内联/同目录测试指纹（升维：Rust #[cfg(test)] / Go *_test.go / 同文件测试不在 /test/ 目录会被漏判 0）
INLINE_TEST = {
    "rust": re.compile(r'#\[cfg\(test\)\]'),
    "go":   re.compile(r'^package\s+\w+_test|func\s+Test\w+\(', re.M),
}
# 上线证据（升维：不止云/CI，含 移动/桌面/库/CLI 多交付类型）
# v1.2 分两级：strong=CI/容器/部署/打包(命中任一→ship=1.0)；weak=CHANGELOG/包 manifest
# (语义依赖交付类型——Web 应用的 package.json 不是发布证据，由执行体按 00 §4 裁定)
SHIP_STRONG = ('.github/workflows','.gitlab-ci.yml','Jenkinsfile','.circleci','azure-pipelines.yml',
               'Dockerfile','docker-compose.yml','compose.yaml','k8s','helm','charts',
               'fastlane','*.xcodeproj',                                             # 移动
               '.goreleaser.yml','Formula','snapcraft.yaml','electron-builder.yml')  # CLI/桌面打包
SHIP_WEAK = ('CHANGELOG.adoc','CHANGELOG.md','CHANGELOG',
             'setup.py','pyproject.toml','Cargo.toml','package.json','*.podspec')    # 库发布 manifest


# 只读自证快照(v1.2 ⑥)：开测 --snapshot 记基线,收尾 --snapshot-verify 对账。
# 全仓走(只排 .git),含 node_modules 等——证明"只读"必须覆盖一切,不能只看生产码。
def snapshot_file(repo):
    return '/tmp/_measure_snapshot_%s.json' % hashlib.md5(repo.encode()).hexdigest()[:8]

def take_snapshot(repo):
    files = {}
    for root, dirs, fns in os.walk(repo):
        dirs[:] = [d for d in dirs if d != '.git']
        for fn in fns:
            p = os.path.join(root, fn)
            try:
                st = os.stat(p)
                files[os.path.relpath(p, repo)] = [st.st_size, round(st.st_mtime, 3)]
            except OSError:
                pass
    return files


def sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True)
    except Exception as e:
        class R: returncode = 1; stdout = ""; stderr = str(e)
        return R()


def walk_files(repo, globs, exts):
    out = []
    for g in globs:
        for p in glob.glob(os.path.join(repo, g), recursive=True):
            if os.path.isfile(p) and os.path.splitext(p)[1] in exts:
                out.append(p)
    # 去重 + 排除噪音目录 + 排除生成码(文件名指纹 or 头部 DO-NOT-EDIT 标记)
    seen = set(); res = []
    for p in sorted(out):
        n = p.replace(os.sep, '/')
        if any(x in n for x in NOISE_DIRS): continue
        if GEN_NAME.search(n): continue
        if p in seen: continue
        try:
            head = ''.join(open(p, encoding='utf-8', errors='ignore').readline() for _ in range(5))
            if GEN_HEADER.search(head): continue
        except Exception:
            pass
        seen.add(p); res.append(p)
    return res


def cloc_code(files, repo):
    """返回 (code, comment, blank) ；cloc 缺失则退化按物理行估算。"""
    if shutil.which('cloc') and files:
        # 文件太多时分批
        code = comment = blank = 0
        BATCH = 400
        for i in range(0, len(files), BATCH):
            r = sh(['cloc', '--quiet', '--csv'] + files[i:i+BATCH])
            for line in r.stdout.splitlines():
                parts = line.split(',')
                # v1.2:语言白名单废除(Vuejs Component/Kotlin 等会被白名单静默丢行)——
                # 收全部数据行，仅排 SUM；表头数字列非 int，由 ValueError 自然跳过
                if len(parts) >= 5 and parts[1] != 'SUM':
                    try:
                        blank += int(parts[2]); comment += int(parts[3]); code += int(parts[4])
                    except ValueError:
                        pass
        if code:
            return code, comment, blank
    # 退化：物理行
    tot = 0
    for p in files:
        try: tot += sum(1 for _ in open(p, encoding='utf-8', errors='ignore'))
        except: pass
    return tot, 0, 0


def run_jscpd(prod_files, lang, repo, no_jscpd):
    """重复维：jscpd（带 --format 修复 + 逐模块聚合）；失败走退化 sort -u 代理。"""
    fmt = {"java":"java","ts":"typescript,tsx,javascript,vue","py":"python","go":"go"}.get(lang, lang)
    if not no_jscpd and shutil.which('jscpd'):
        # v1.2 口径死规则(02 §⑥)落地·变体免疫：被测机的 `jscpd` 可能是 cpd(Rust 重写)等变体——
        # --ignore 等旗标不通用(实测 cpd 5.0.4 无 --ignore,加了直接 usage 报错退出→静默掉退化代理,
        # 与 grep→ugrep 同类坑)。免疫法 = 把生产文件**镜像到 /tmp** 再扫:任何变体看到的都只有
        # 生产码,不依赖任何排除旗标;只读铁律不破(镜像在 /tmp,被测仓零写入)。
        # 逐「模块根」聚合（dogfood：多目录一次传 jscpd 会归 0）
        # v1.2:模块根='/src/'前缀(Maven backend 与前端 frontend/src 都命中)，无 /src/ 退仓根
        # (旧法只认 /src/(main|test)/，非 Maven 布局退化成逐文件扫，跨文件克隆全漏)
        roots = sorted({p.replace(os.sep,'/').split('/src/')[0] if '/src/' in p.replace(os.sep,'/')
                        else repo for p in prod_files})
        if not roots or repo in roots: roots = [repo]   # 仓根在列→只扫仓根(防嵌套双算)
        tot_dup = tot_lines = 0; per = []
        out = '/tmp/_measure_jscpd'; mirror = '/tmp/_measure_jscpd_src'
        for root in roots:
            rn = root.replace(os.sep, '/')
            sub = [p for p in prod_files
                   if p.replace(os.sep, '/').startswith(rn + '/') or p.replace(os.sep, '/') == rn]
            shutil.rmtree(out, ignore_errors=True); os.makedirs(out, exist_ok=True)
            shutil.rmtree(mirror, ignore_errors=True)
            for p in sub:
                dst = os.path.join(mirror, os.path.relpath(p, root))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy(p, dst)
            r = sh(['jscpd','--min-lines','5','--min-tokens','50','--silent',
                    '--format',fmt,'--reporters','json','--output',out, mirror])
            jr = os.path.join(out,'jscpd-report.json')
            if os.path.exists(jr):
                try:
                    s = json.load(open(jr))['statistics']['total']
                    tot_dup += s['duplicatedLines']; tot_lines += s['lines']
                    if s['lines']:
                        per.append({"module": root.split('/')[-1], "rate": round(s['duplicatedLines']/s['lines'],4)})
                except Exception:
                    pass
        if tot_lines:
            per.sort(key=lambda x: -x['rate'])
            return {"tool":"jscpd", "dup_rate": round(tot_dup/tot_lines,4),
                    "dup_lines": tot_dup, "total_lines": tot_lines, "top_modules": per[:8],
                    "anchors":"jscpd"}
    # 退化代理（02 §⑥ 死规则：jscpd 缺失/失败必走退化，禁退中性）
    nontrivial = []
    for p in prod_files:
        for ln in code_text(p).splitlines():   # v1.2:.vue 只取 <script>，模板行不进退化代理
            s = ln.strip()
            if len(s) <= 20: continue
            if s.startswith(('//','*','/*','import','package','#')): continue
            nontrivial.append(s)
    uniq = len(set(nontrivial)); tot = len(nontrivial) or 1
    dup_rate = round(1 - uniq/tot, 4)
    return {"tool":"degraded-sortu", "dup_rate": dup_rate, "unique": uniq, "nontrivial": tot,
            "anchors":"degraded"}


def tarjan_scc(nodes, g):
    """Tarjan 强连通分量(v1.2 抽出共用：java 包级 / ts 文件级一致性同用一份，防口径分叉)。"""
    idx={}; low={}; onst={}; st=[]; cnt=[0]; sccs=[]
    sys.setrecursionlimit(300000)
    def strong(v):
        idx[v]=low[v]=cnt[0]; cnt[0]+=1; st.append(v); onst[v]=True
        for w in g[v]:
            if w not in idx: strong(w); low[v]=min(low[v],low[w])
            elif onst.get(w): low[v]=min(low[v],idx[w])
        if low[v]==idx[v]:
            comp=[]
            while True:
                w=st.pop(); onst[w]=False; comp.append(w)
                if w==v: break
            sccs.append(comp)
    for v in list(nodes):
        if v not in idx: strong(v)
    return sccs


def import_cycles(prod_files, ns):
    """一致性维主路径(只读·dogfood 落地)：源码 import 包依赖图 → Tarjan SCC →
    filesInCycles占比。替代 jdeps(需编译=禁止写操作)。仅对有 package/import 的语言(JVM)。"""
    pat = LANG["java"]
    pkg_re = re.compile(pat["pkg"], re.M); imp_re = re.compile(pat["import"], re.M)
    edges = set(); nodes = set(); pkg_files = collections.defaultdict(list); pkgs = []
    for p in prod_files:
        t = open(p, encoding='utf-8', errors='ignore').read()
        mp = pkg_re.search(t)
        if not mp: continue
        pk = mp.group(1); nodes.add(pk); pkg_files[pk].append(p); pkgs.append(pk)
    if not ns:  # 自动探测主命名空间(出现最多的前两段)
        c = collections.Counter('.'.join(p.split('.')[:2]) for p in pkgs)
        ns = c.most_common(1)[0][0] if c else ""
    for p in prod_files:
        t = open(p, encoding='utf-8', errors='ignore').read()
        mp = pkg_re.search(t)
        if not mp: continue
        pk = mp.group(1)
        for m in imp_re.finditer(t):
            imp = m.group(1)
            if ns and not imp.startswith(ns): continue
            ipk = '.'.join(imp.split('.')[:-1])
            if ipk and ipk != pk:
                edges.add((pk, ipk)); nodes.add(ipk)
    if len(nodes) < 8:
        return {"method":"import-pkg-scc","ns":ns,"pkgs":len(nodes),"too_small":True,
                "ratio":None,"goodness":None,"note":"<8 包·无跨文件耦合可测·退中性标 ref"}
    g = collections.defaultdict(list)
    for a, b in edges: g[a].append(b)
    cyc=[c for c in tarjan_scc(nodes, g) if len(c)>1]
    in_cyc=set(x for c in cyc for x in c)
    graph_pkgs=set(a for a,_ in edges)|set(b for _,b in edges)
    ratio=round(len(in_cyc)/len(graph_pkgs),4) if graph_pkgs else 0
    biggest=sorted(cyc,key=len,reverse=True)[:3]
    return {"method":"import-pkg-scc","ns":ns,"pkgs":len(nodes),"graph_pkgs":len(graph_pkgs),
            "edges":len(edges),"cycles":len(cyc),"pkgs_in_cycles":len(in_cyc),
            "ratio":ratio,"goodness":round(1-ratio,4),
            "biggest_cycles":[[x.replace(ns+'.','') for x in c[:5]] for c in biggest]}


def import_cycles_ts(prod_files, repo):
    """一致性维主路径(TS/Vue·v1.2)：文件级 import 依赖图 → Tarjan SCC。
    madge 实测会崩(Babel Flow 解析 TS 泛型 crash)且默认不解析 .vue → 内置确定性同法退路(02 §⑦)。
    解析静态 import/export-from + 动态 import()；'@/'→该文件所属模块的 src/(Vite 约定)；相对路径补全后缀。"""
    fset = {p.replace(os.sep, '/') for p in prod_files}
    imp_re = re.compile(r'''(?:^|\n)\s*(?:import|export)\s+(?:[^'"\n]*?from\s+)?['"]([^'"]+)['"]''')
    dyn_re = re.compile(r'''import\(\s*['"]([^'"]+)['"]\s*\)''')
    def resolve(frm, spec):
        if spec.startswith('@/'):
            i = frm.rfind('/src/')
            if i < 0: return None
            base = frm[:i] + '/src/' + spec[2:]
        elif spec.startswith('.'):
            base = os.path.normpath(os.path.join(os.path.dirname(frm), spec)).replace(os.sep, '/')
        else:
            return None
        for c in (base, base+'.ts', base+'.tsx', base+'.vue', base+'.js', base+'.jsx',
                  base+'/index.ts', base+'/index.tsx', base+'/index.js'):
            if c in fset: return c
        return None
    g = collections.defaultdict(list); nodes = set(fset)
    for p in prod_files:
        f = p.replace(os.sep, '/')
        t = code_text(p)
        for m in list(imp_re.finditer(t)) + list(dyn_re.finditer(t)):
            r = resolve(f, m.group(1))
            if r and r != f and r not in g[f]: g[f].append(r)
    if len(nodes) < 8:
        return {"method":"import-file-scc","files":len(nodes),"too_small":True,
                "ratio":None,"goodness":None,"note":"<8 源文件·无跨文件耦合可测·退中性标 ref"}
    cyc=[c for c in tarjan_scc(nodes, g) if len(c)>1]
    in_cyc=set(x for c in cyc for x in c)
    participants=set(g.keys())|{x for vs in g.values() for x in vs}
    ratio=round(len(in_cyc)/len(participants),4) if participants else 0
    biggest=sorted(cyc,key=len,reverse=True)[:3]
    return {"method":"import-file-scc","files":len(nodes),"graph_files":len(participants),
            "edges":sum(len(v) for v in g.values()),"cycles":len(cyc),"files_in_cycles":len(in_cyc),
            "ratio":ratio,"goodness":round(1-ratio,4),
            "biggest_cycles":[[os.path.relpath(x, repo) for x in c[:5]] for c in biggest]}


def big_files(prod_files, prod_code, repo):
    rows=[]; big_phys=0; tot_phys=0
    for p in prod_files:
        try: n=sum(1 for _ in open(p,encoding='utf-8',errors='ignore'))
        except: continue
        tot_phys+=n
        if n>500: rows.append((n,p)); big_phys+=n
    rows.sort(reverse=True)
    # bf 按 code 行口径近似 = 大文件物理行 × (prod_code/tot_phys)
    ratio_code = round(big_phys/tot_phys * (prod_code/tot_phys if tot_phys else 0) /
                       (prod_code/tot_phys if tot_phys else 1), 4) if tot_phys else 0
    bf = round((big_phys/tot_phys) if tot_phys else 0, 4)  # 物理行占比(主用)
    # v1.2:repo 相对路径(旧法按 /src/main/ 截取，非 Maven 文件会泄露绝对路径)
    return {"count":len(rows),"bf_phys":bf,
            "top":[{"loc":n,"file":os.path.relpath(pp, repo)} for n,pp in rows[:10]]}


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("repo")
    ap.add_argument("--lang", default="java")
    ap.add_argument("--prod-glob", action="append", default=[])
    ap.add_argument("--test-glob", action="append", default=[])
    ap.add_argument("--ns", default="")
    ap.add_argument("--no-jscpd", action="store_true")
    ap.add_argument("--snapshot", action="store_true", help="开测前记录全仓只读基线(文件清单+mtime→/tmp)")
    ap.add_argument("--snapshot-verify", action="store_true", help="收尾与基线对账,输出 PASS/FAIL(只读自证)")
    a=ap.parse_args()
    repo=os.path.abspath(a.repo)

    # v1.2 ⑥ 只读自证模式(不进测量,单独早退)
    if a.snapshot or a.snapshot_verify:
        sp = snapshot_file(repo)
        if a.snapshot:
            files = take_snapshot(repo)
            json.dump({"repo": repo, "files": files}, open(sp, 'w'))
            print(json.dumps({"snapshot": sp, "files": len(files),
                              "note": "只读基线已记录(/tmp),出卡后跑 --snapshot-verify 自证"}, ensure_ascii=False))
            return
        if not os.path.exists(sp):
            print(json.dumps({"readonly_proof": "NO-BASELINE",
                              "note": "未找到开测基线快照——开测时漏跑 --snapshot,无法自证"}, ensure_ascii=False))
            return
        old = json.load(open(sp))["files"]
        new = take_snapshot(repo)
        added = sorted(set(new) - set(old)); removed = sorted(set(old) - set(new))
        modified = sorted(k for k in set(old) & set(new) if old[k] != new[k])
        ok = not (added or removed or modified)
        print(json.dumps({"readonly_proof": "PASS" if ok else "FAIL",
                          "added": added[:20], "removed": removed[:20], "modified": modified[:20],
                          "note": "PASS=被测仓零写入;FAIL=评分作废、立即上报用户"},
                         ensure_ascii=False, indent=2))
        return
    spec=LANG.get(a.lang, LANG["java"])
    pg=spec["prod_glob"]
    prod_globs=a.prod_glob or (list(pg) if isinstance(pg, (list, tuple)) else [pg])
    test_globs=a.test_glob or list(spec["test_glob"])
    exts=spec["ext"]

    # v1.1：先并集再按 02 §② 口径分类（旧版 prod 含同目录测试文件且剔除方向反了 → test_files 恒 0）
    cand=sorted(set(walk_files(repo, prod_globs+test_globs, exts)))
    if a.lang == "ts": cand = drop_compiled_js(cand)   # v1.2:同 stem .ts+.js 共存弃 .js(编译产物)
    prod=[p for p in cand if not is_test_file(p)]
    test=[p for p in cand if is_test_file(p)]

    # v1.2:.vue 抽 <script> 块进 grep 指标(模板/样式不进 decl/catch 计数；体量/结构仍用全文件)
    allc='\n'.join(code_text(p) for p in prod)

    # 体量
    pcode,pcom,pblank=cloc_code(prod, repo)
    tcode,_,_=cloc_code(test, repo)
    # 注释剔 license 头
    lic_lines=sum(1 for p in prod for ln in open(p,encoding='utf-8',errors='ignore') if LICENSE_LINE.search(ln))

    # 命名
    decls=re.findall(spec["decl"], allc)
    bad=sum(1 for d in decls if d not in NAME_EXEMPT and
            ((len(d)==1 and d not in ONE_OK) or WEAK.match(d)))
    total=len(decls)
    naming_good=round(1-bad/total,4) if total>=200 else 0.85

    # 错误
    ec=len(re.findall(spec["empty_catch"], allc))
    pst=len(re.findall(spec["swallow"], allc))
    bc=len(re.findall(spec["broad_catch"], allc))
    tc=len(re.findall(spec["total_catch"], allc))
    B=ec+pst+bc*0.3
    r=B/(pcode/1000) if pcode else 0
    err_good=round(1/(1+r),4)

    # 注释（raw + 剔 license）
    com_ratio=round(pcom/pcode,4) if pcode else 0
    com_ratio_excl=round(max(0,pcom-lic_lines)/pcode,4) if pcode else 0

    # 领域/并发(供 B/D_alg 判断)
    enums=len(re.findall(spec["enum"], allc))
    switches=len(re.findall(spec["switch"], allc))
    cases=len(re.findall(spec["case"], allc))
    conc=sum(1 for p in prod if re.search(
        r'synchronized|ReentrantLock|Atomic(Integer|Boolean|Long|Reference)|ConcurrentHashMap|CompletableFuture|CountDownLatch|BlockingQueue|ExecutorService',
        code_text(p)))

    # 完成度
    # v1.2:.vue 的完成度标记用全文件扫——敬请期待/ComingSoon 等占位常写在 <template> 里,
    # 只扫 <script> 会漏报占位信号(TODO 误中模板正文的概率远小于漏报)
    allc_full = allc if not any(p.endswith('.vue') for p in prod) else \
                '\n'.join(open(p,encoding='utf-8',errors='ignore').read() for p in prod)
    todo=len(re.findall(r'\bTODO\b', allc_full)); fixme=len(re.findall(r'\bFIXME\b|\bXXX\b|\bHACK\b', allc_full))
    unsup=len(re.findall(r'UnsupportedOperationException|NotImplementedError|todo!\(', allc_full))
    notimpl=len(re.findall(r'敬请期待|ComingSoon|DeferredPlaceholder|not[ _]implemented', allc_full, re.I))
    markers=todo+fixme+unsup+notimpl
    depth=round(max(0.5,min(1.0, 1-(markers/(pcode/1000))/10 if pcode else 1)),4)

    # 上线证据(ship)·多交付类型(云/移动/桌面/库/CLI)
    # v1.2:查到 3 层深(backend/Dockerfile 这类一层下证据旧版漏判)+通配修复+package.json 语义闸
    def ship_hits(patterns):
        hits=[]
        for f in patterns:
            found=None
            for d in ('', '*/', '*/*/'):
                for p in sorted(glob.glob(os.path.join(repo, d+f))):
                    n=p.replace(os.sep,'/')+('/' if os.path.isdir(p) else '')
                    if any(x in n for x in NOISE_DIRS): continue
                    if f.endswith('package.json'):
                        try:
                            pj=json.load(open(p, encoding='utf-8'))
                            if pj.get('private') is True or 'version' not in pj: continue
                        except Exception:
                            continue
                    found=os.path.relpath(p, repo); break
                if found: break
            if found: hits.append(found)
        return hits
    ship_strong=ship_hits(SHIP_STRONG); ship_weak=ship_hits(SHIP_WEAK)
    unc=uncovered_source(repo, set(exts))   # v1.2 盲区探测
    # 内联测试补测(升维:Rust #[cfg(test)] / Go 同目录 *_test.go 不在 /test/ 会被漏判 0)
    inline_test=None
    if a.lang in INLINE_TEST:
        hits=sum(len(INLINE_TEST[a.lang].findall(open(p,encoding='utf-8',errors='ignore').read())) for p in prod)
        inline_test={"lang":a.lang,"marker_hits":hits,
                     "note":"内联测试存在→测试维不可判 0;须把内联/同目录测试块计入 test_code(本脚本 test-glob 已含 *_test.*,Rust 内联需人工补量或专用工具)"}

    out={
        "repo":repo, "lang":a.lang,
        "size":{"prod_code":pcode,"prod_files":len(prod),"test_code":tcode,"test_files":len(test),
                "comment":pcom,"comment_excl_license":max(0,pcom-lic_lines),"license_header_lines":lic_lines,
                "test_ratio":round(tcode/pcode,4) if pcode else 0},
        "naming":{"total_decls":total,"bad":bad,"goodness":naming_good},
        "error":{"empty_catch":ec,"swallow":pst,"broad_catch":bc,"total_catch":tc,
                 "B":round(B,2),"r":round(r,4),"goodness":err_good},
        "comment":{"ratio":com_ratio,"ratio_excl_license":com_ratio_excl},
        "structure":big_files(prod, pcode, repo),
        "duplication":run_jscpd(prod, a.lang, repo, a.no_jscpd),
        "consistency":import_cycles(prod, a.ns) if a.lang=="java" else
                      import_cycles_ts(prod, repo) if a.lang=="ts" else
                      {"method":"n/a-use-native-tool","note":"Py→pydeps/import-linter,Go→go mod graph(见 02 §⑦);原生工具跑不通→源码 import 图 SCC 同法"},
        "domain":{"enums":enums,"switch":switches,"case":cases},
        "concurrency_files":conc,
        "completeness":{"todo":todo,"fixme_xxx_hack":fixme,"unsupported":unsup,"notimpl":notimpl,
                        "markers":markers,"depth":depth},
        "ship_evidence":{"strong":ship_strong,"weak_manifest":ship_weak,
            "note":"strong(CI/容器/部署/打包)命中任一→ship=1.0;weak(CHANGELOG/包 manifest)由执行体按 00 §4 交付类型裁定——交付类型=库/CLI 才算,Web 应用的 package.json 不算"},
        "inline_test":inline_test,
        "uncovered_source":({"exts":unc,
            "note":"⚠ 仓内存在未被本次 --lang 覆盖的源码(≥5 文件/扩展名)——按评分引擎 STEP2 多语言死规则分语言补跑、按生产码行加权合并,勿静默漏测"}
            if unc else None),
        "_note":"goodness 为按 standards/02 公式的便利预算；体量档/sizeFactor/总分/段位以 00、02 为唯一真源，本脚本不出。生成码/vendored 已按 NOISE_DIRS+生成指纹排除。",
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__=="__main__":
    main()
