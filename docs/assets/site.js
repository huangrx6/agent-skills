(() => {
  const app = document.getElementById('app');
  const crumbsEl = document.getElementById('toolbar-crumbs');
  const hintTextEl = document.getElementById('toolbar-hint-text');
  const floatingDock = document.getElementById('floating-dock');
  const backTopBtn = document.getElementById('back-top-fab');
  const menuModal = document.getElementById('menu-modal');
  const menuOpenBtn = document.getElementById('menu-open-btn');
  const menuCloseBtn = document.getElementById('menu-close-btn');
  const menuSearchInput = document.getElementById('menu-search');
  const menuSkillsList = document.getElementById('menu-skills-list');
  const toastEl = document.getElementById('nb-toast');

  const state = {
    data: null,
    activeCategory: 'all',
    query: '',
    currentView: 'home',
    toastTimer: null,
  };

  const syncFloatingControls = () => {
    const y = window.scrollY;
    if (backTopBtn) backTopBtn.hidden = y < 360;
    if (floatingDock) {
      const showOnView = state.currentView === 'skill' || state.currentView === 'docs';
      floatingDock.hidden = !(showOnView && y > 240);
    }
  };

  const esc = (str) =>
    String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');

  const showToast = (message) => {
    if (!toastEl) return;
    toastEl.textContent = message;
    toastEl.hidden = false;
    window.clearTimeout(state.toastTimer);
    state.toastTimer = window.setTimeout(() => {
      toastEl.hidden = true;
    }, 1800);
  };

  const copyText = async (text, feedback = '已复制到剪贴板') => {
    try {
      await navigator.clipboard.writeText(text);
      showToast(feedback);
      return true;
    } catch (err) {
      showToast('复制失败，请手动选中复制');
      return false;
    }
  };

  const setMenuOpen = (open) => {
    if (!menuModal) return;
    menuModal.hidden = !open;
    document.body.style.overflow = open ? 'hidden' : '';
    if (open && menuSearchInput) {
      menuSearchInput.value = '';
      renderMenuSkills('');
      window.setTimeout(() => menuSearchInput.focus(), 30);
    }
  };

  const renderMenuSkills = (keyword = '') => {
    if (!menuSkillsList || !state.data) return;
    const q = keyword.trim().toLowerCase();
    const list = state.data.skills.filter((s) => {
      if (!q) return true;
      return (
        s.name.toLowerCase().includes(q) ||
        s.subtitle.toLowerCase().includes(q) ||
        s.what.toLowerCase().includes(q) ||
        s.category.toLowerCase().includes(q)
      );
    });
    if (!list.length) {
      menuSkillsList.innerHTML = '<p style="margin:8px 0;font-size:13px;color:#555;">没有匹配的 skill。</p>';
      return;
    }
    menuSkillsList.innerHTML = list
      .map(
        (s) => `
      <a class="menu-skill-row" href="#/skill/${esc(s.name)}">
        <div>
          <strong>${esc(s.name)}</strong>
          <span class="menu-skill-sub">${esc(s.subtitle || s.category)}</span>
        </div>
        <span class="nb-tag nb-tag-${esc(s.accent)}">${esc(s.categoryCode)}</span>
      </a>`
      )
      .join('');
  };

  const parseRoute = () => {
    const raw = (window.location.hash || '#/').replace(/^#/, '');
    const [pathPart, queryPart] = raw.split('?');
    const parts = pathPart.split('/').filter(Boolean);
    const params = new URLSearchParams(queryPart || '');
    if (!parts.length) return { view: 'home', params };
    if (parts[0] === 'skills') return { view: 'skills', params };
    if (parts[0] === 'skill' && parts[1]) return { view: 'skill', slug: decodeURIComponent(parts[1]), params };
    if (parts[0] === 'docs') return { view: 'docs', slug: decodeURIComponent(parts[1] || 'getting-started'), params };
    return { view: 'home', params };
  };

  const updateToolbar = (items, hint) => {
    if (crumbsEl) {
      crumbsEl.innerHTML = items
        .map(
          (item) =>
            `<a class="nb-pill${item.active ? ' is-active' : ''}" href="${esc(item.href)}">${esc(item.label)}</a>`
        )
        .join('');
    }
    if (hintTextEl) {
      hintTextEl.textContent = hint;
    }
  };

  const renderFooter = () => {
    const m = state.data.meta;
    return `
      <footer class="site-footer">
        <div class="wrap footer-inner">
          <p><strong>${esc(m.siteName)}</strong> · ${m.skillCount} 个可独立安装的 Skill · 单源数据驱动 · ${esc(m.license)}</p>
          <nav class="footer-links" aria-label="页脚链接">
            <a href="#/">首页</a>
            <a href="#/skills">SKILLS.EXE</a>
            <a href="#/docs/getting-started">文档</a>
            <a href="${esc(m.repoUrl)}" target="_blank" rel="noreferrer">GitHub ↗</a>
            <a href="${esc(m.homeUrl)}">huangrx6.github.io</a>
          </nav>
        </div>
      </footer>`;
  };

  const renderCartridgeCard = (skill) => {
    const metaBadges = [];
    if (skill.scriptCount) metaBadges.push(`${skill.scriptCount} 脚本`);
    if (skill.refCount) metaBadges.push(`${skill.refCount} 参考`);
    const statsLabel = metaBadges.length ? metaBadges.join(' · ') : '纯流程规范';
    const outputsHtml = (skill.outputs || [])
      .slice(0, 4)
      .map((o) => `<span class="out-chip">${esc(o)}</span>`)
      .join('');

    return `
      <article class="cartridge-card" data-skill="${esc(skill.name)}">
        <div class="cartridge-top accent-${esc(skill.accent)}">
          <span class="cartridge-grip">CHOOSE · #${String(skill.index).padStart(2, '0')}</span>
          <span class="cartridge-cat">${esc(skill.categoryCode)}</span>
        </div>
        <div class="cartridge-body">
          <div class="cartridge-id">${esc(skill.name)}</div>
          <h3 class="cartridge-title">
            <a href="#/skill/${esc(skill.name)}">${esc(skill.subtitle || skill.name)}</a>
          </h3>
          <p class="cartridge-desc">${esc(skill.what)}</p>
          <div class="cartridge-outputs">${outputsHtml}</div>
        </div>
        <div class="cartridge-foot">
          <span class="cartridge-stats">${esc(statsLabel)}</span>
          <div class="cartridge-btns">
            <button class="mini-btn" type="button" data-copy-cli="${esc(skill.installCli)}">复制 CLI</button>
            <a class="mini-btn mini-btn-primary" href="#/skill/${esc(skill.name)}">档案 →</a>
          </div>
        </div>
      </article>`;
  };

  const filterSkills = () => {
    const q = state.query.trim().toLowerCase();
    return state.data.skills.filter((s) => {
      if (state.activeCategory !== 'all' && s.categoryId !== state.activeCategory) {
        return false;
      }
      if (!q) return true;
      return (
        s.name.toLowerCase().includes(q) ||
        s.subtitle.toLowerCase().includes(q) ||
        s.what.toLowerCase().includes(q) ||
        s.output.toLowerCase().includes(q) ||
        s.category.toLowerCase().includes(q)
      );
    });
  };

  const refreshCatalogGrid = () => {
    const grid = document.getElementById('cartridge-grid');
    const status = document.getElementById('catalog-status-text');
    const clearBtn = document.getElementById('catalog-clear-btn');
    if (!grid) return;

    const list = filterSkills();
    if (status) {
      status.textContent = `显示 ${list.length} / ${state.data.skills.length} 张卡带`;
    }
    if (clearBtn) {
      clearBtn.hidden = state.activeCategory === 'all' && !state.query.trim();
    }

    document.querySelectorAll('[data-cat-btn]').forEach((btn) => {
      btn.classList.toggle('is-active', btn.dataset.catBtn === state.activeCategory);
    });

    if (!list.length) {
      grid.innerHTML = `
        <div class="empty-state">
          <h3>没有找到匹配的 Skill 卡带</h3>
          <p>试试更换关键词（如 git、ppt、测试、周报）或切换回「全部 SKILLS」。</p>
          <button class="nb-btn nb-btn-yellow nb-btn-sm" type="button" id="empty-reset-btn">重置筛选</button>
        </div>`;
      const reset = document.getElementById('empty-reset-btn');
      if (reset) {
        reset.addEventListener('click', () => {
          state.activeCategory = 'all';
          state.query = '';
          const input = document.getElementById('catalog-search');
          if (input) input.value = '';
          refreshCatalogGrid();
        });
      }
      return;
    }

    grid.innerHTML = list.map(renderCartridgeCard).join('');
  };

  const renderHome = (scrollToCatalog = false) => {
    const { meta, categories, docs } = state.data;
    document.title = `${meta.siteName} — 可执行、可验证的 Agent Skill 仓库`;
    updateToolbar(
      [
        { label: 'HOME', href: '#/', active: !scrollToCatalog },
        { label: 'SKILLS.EXE', href: '#/skills', active: scrollToCatalog },
        { label: 'DOCS', href: '#/docs/getting-started', active: false },
      ],
      '挑选一张 Skill 卡带 — 点击查看档案与一键安装命令'
    );
    state.currentView = 'home';
    syncFloatingControls();

    const quickClone = `git clone ${meta.repoUrl}.git\ncd agent-skills\npython3 tools/install_skills.py`;
    const cliInstall = `npx skills add ${meta.repoUrl} \\\n  -a claude-code -a codex -g`;

    const catButtons = [
      `<button class="lib-cat-btn${state.activeCategory === 'all' ? ' is-active' : ''}" type="button" data-cat-btn="all">
        <span>全部 SKILLS</span><span class="lib-count">${meta.skillCount}</span>
      </button>`,
      ...categories.map(
        (c) => `<button class="lib-cat-btn${state.activeCategory === c.id ? ' is-active' : ''}" type="button" data-cat-btn="${esc(c.id)}">
          <span>${esc(c.name)}</span><span class="lib-count">${c.count}</span>
        </button>`
      ),
    ].join('');

    const mobileTabs = [
      `<button class="nb-pill${state.activeCategory === 'all' ? ' is-active' : ''}" type="button" data-cat-btn="all">全部 (${meta.skillCount})</button>`,
      ...categories.map(
        (c) => `<button class="nb-pill${state.activeCategory === c.id ? ' is-active' : ''}" type="button" data-cat-btn="${esc(c.id)}">${esc(c.name)} (${c.count})</button>`
      ),
    ].join('');

    const docTilesHtml = docs
      .map(
        (d) => `
      <a class="doc-tile" href="#/docs/${esc(d.slug)}">
        <div class="doc-tile-head">
          <span class="nb-tag nb-tag-${esc(d.accent)}">${esc(d.num)} · ${esc(d.eyebrow)}</span>
          <span aria-hidden="true">→</span>
        </div>
        <h3>${esc(d.title)}</h3>
        <p>${esc(d.lead)}</p>
      </a>`
      )
      .join('');

    app.innerHTML = `
      <section class="hero-band bg-ribbed-orange">
        <div class="wrap">
          <div class="hero-grid">
            <div class="hero-plaque">
              <span class="rivet rivet-tl" aria-hidden="true"></span>
              <span class="rivet rivet-tr" aria-hidden="true"></span>
              <span class="rivet rivet-bl" aria-hidden="true"></span>
              <span class="rivet rivet-br" aria-hidden="true"></span>
              <p class="hero-kicker">AGENT SKILLS · MODULAR PLAYBOOKS</p>
              <h1 class="hero-title">
                把重复的工作方法，<br>
                写成 <span class="hl-orange">Agent 能执行</span>、<br>
                也能 <span class="hl-mark">验证</span> 的 skill。
              </h1>
              <p class="hero-lede">
                ${meta.skillCount} 个可独立安装的能力，覆盖内容表达、知识工作、开发流程与产研工程全链路。
                每个 skill 均含触发入口、确定性脚本或深度参考与门控验证，单一数据驱动、随扩随用。
              </p>
              <div class="hero-chips">
                <span class="nb-tag nb-tag-yellow">单源 JSON 驱动</span>
                <span class="nb-tag nb-tag-mint">独立可装 · 零耦合</span>
                <span class="nb-tag nb-tag-blue">CLAUDE CODE / CODEX / CURSOR</span>
              </div>
              <div class="hero-actions">
                <a class="nb-btn nb-btn-yellow" href="#/skills">打开 SKILLS.EXE ↓</a>
                <a class="nb-btn" href="#/docs/getting-started">开始使用 →</a>
              </div>
              <div class="hero-badges-row" aria-label="核心特性徽章">
                <div class="enamel-badge">
                  <img src="assets/img/badge-verified.webp" alt="可验证门控徽章" width="46" height="46">
                  <div class="enamel-badge-meta"><strong>VERIFIED</strong><span>结构与单测门控</span></div>
                </div>
                <div class="enamel-badge">
                  <img src="assets/img/badge-modular.webp" alt="模块化卡带徽章" width="46" height="46">
                  <div class="enamel-badge-meta"><strong>MODULAR</strong><span>单装或自由组合</span></div>
                </div>
                <div class="enamel-badge">
                  <img src="assets/img/badge-terminal.webp" alt="脚本执行徽章" width="46" height="46">
                  <div class="enamel-badge-meta"><strong>RUNNABLE</strong><span>脚本落地文件</span></div>
                </div>
              </div>
            </div>

            <div class="nb-window workbench-window">
              <div class="nb-titlebar">
                <span>WORKBENCH.EXE // READY</span>
                <span class="nb-dots" aria-hidden="true"><i></i><i></i><i class="is-red"></i></span>
              </div>
              <div class="workbench-art-wrap">
                <img class="workbench-art" src="assets/img/hero-workbench.webp" alt="Agent Skills 复古工作台插画" width="1100" height="821">
              </div>
              <div class="workbench-cli">
                <div class="workbench-cli-head">
                  <span>$ QUICK_START.SH — 软链安装至 ~/.agents/skills/</span>
                  <button class="cli-copy-btn" type="button" data-copy-text="${esc(quickClone)}">复制命令</button>
                </div>
                <pre><code>${esc(quickClone)}</code></pre>
              </div>
            </div>
          </div>

          <div class="stats-row" aria-label="项目关键指标">
            <div class="stat-card">
              <span class="stat-value">${meta.skillCount}</span>
              <span class="stat-label">可独立安装的 SKILLS 卡带</span>
            </div>
            <div class="stat-card">
              <span class="stat-value">${meta.categoryCount}</span>
              <span class="stat-label">覆盖内容、知识、开发与研发场景</span>
            </div>
            <div class="stat-card">
              <span class="stat-value">1 JSON</span>
              <span class="stat-label">数据与页面解耦 · 百个 Skill 零膨胀</span>
            </div>
            <div class="stat-card">
              <span class="stat-value">MIT</span>
              <span class="stat-label">${esc(meta.pythonReq)} · 开源可验</span>
            </div>
          </div>
        </div>
      </section>

      <section class="catalog-band bg-ribbed-blue" id="skills-section">
        <div class="wrap">
          <div class="band-header band-header-light">
            <div>
              <span class="ribbon-label ribbon-label-blue">// INTERACTIVE CARTRIDGE LIBRARY</span>
              <h2>SKILLS.EXE · 能力卡带库</h2>
              <p>所有卡片由 <code>data/site-data.json</code> 动态渲染，新增 skill 只需维护 Markdown 源文件并运行一次构建。</p>
            </div>
          </div>

          <div class="nb-window">
            <div class="nb-titlebar">
              <span>SKILLS.EXE — ${meta.skillCount} MODULES LOADED</span>
              <span class="nb-dots" aria-hidden="true"><i></i><i></i><i class="is-red"></i></span>
            </div>
            <div class="skills-exe-body">
              <aside class="library-sidebar" aria-label="Skill 分类">
                <p class="library-heading">LIBRARY</p>
                ${catButtons}
                <div class="library-foot">
                  <strong>// DATA-DRIVEN</strong>
                  不再为每个 skill 复制一份静态页面壳；全部文档与索引集中在单份 JSON，扩展再多也能瞬时检索。
                </div>
              </aside>
              <div class="catalog-workspace">
                <div class="catalog-mobile-tabs">${mobileTabs}</div>
                <div class="catalog-controls">
                  <div class="search-box">
                    <span class="search-ico" aria-hidden="true">⌕</span>
                    <input id="catalog-search" type="search" value="${esc(state.query)}" placeholder="搜索名称、场景或产物（如 git / ppt / 测试）" autocomplete="off">
                    <span class="search-kbd" aria-hidden="true">/</span>
                  </div>
                  <div class="catalog-status">
                    <span id="catalog-status-text"></span>
                    <button class="mini-btn" id="catalog-clear-btn" type="button" hidden>清空筛选</button>
                  </div>
                </div>
                <div class="cartridge-grid" id="cartridge-grid"></div>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section class="principles-band bg-grey-band">
        <div class="wrap">
          <span class="ribbon-label">ARCHITECTURE · 怎么运作</span>
          <h2 class="band-title-dark">入口、执行、验证三件事固定下来</h2>
          <div class="principles-card">
            <p class="section-slash">// DESIGN PRINCIPLES</p>
            <div class="principles-grid">
              <div class="principle-item">
                <div class="principle-icon" aria-hidden="true">
                  <svg viewBox="0 0 64 64" width="58" height="58">
                    <path d="M6 32C14 18 23 14 32 14s18 4 26 18c-8 14-17 18-26 18S14 46 6 32Z" fill="#ffd31e" stroke="#000" stroke-width="3" stroke-linejoin="round"/>
                    <circle cx="32" cy="32" r="10" fill="#002af0" stroke="#000" stroke-width="3"/>
                    <circle cx="32" cy="32" r="4" fill="#fff"/>
                  </svg>
                </div>
                <h3>01 · 入口（SKILL.MD）</h3>
                <p>用清晰的中英双语触发边界和分流表定义“什么时候用、什么时候不用”，不靠临场发挥。</p>
              </div>
              <div class="principle-item">
                <div class="principle-icon" aria-hidden="true">
                  <svg viewBox="0 0 64 64" width="58" height="58">
                    <path d="M36 6 14 35h16l-4 23 24-30H34l2-22Z" fill="#f3670e" stroke="#000" stroke-width="3" stroke-linejoin="round"/>
                  </svg>
                </div>
                <h3>02 · 执行（SCRIPTS/）</h3>
                <p>把容易漂移的确定性检查、渲染与预检写成零膨胀 Python 脚本，产物落到普通文件，不锁在对话里。</p>
              </div>
              <div class="principle-item">
                <div class="principle-icon" aria-hidden="true">
                  <svg viewBox="0 0 64 64" width="58" height="58">
                    <path d="M32 6 54 14v17c0 14-9 23-22 27C19 54 10 45 10 31V14L32 6Z" fill="#84ebb4" stroke="#000" stroke-width="3" stroke-linejoin="round"/>
                    <path d="m22 32 7 7 14-15" fill="none" stroke="#000" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>
                  </svg>
                </div>
                <h3>03 · 验证（GATE & TESTS）</h3>
                <p>结构校验、指针检查、锁文件、触发边界集与跨 Python 版本回归守住底线；产物质量单独实测验收。</p>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section class="install-band bg-ribbed-yellow">
        <div class="wrap">
          <span class="ribbon-label">INSTALL.SH · 快速安装与文档</span>
          <h2 class="band-title-dark">本机开发软链，或官方 CLI 按需选装</h2>
          <div class="install-windows">
            <div class="nb-window">
              <div class="nb-titlebar nb-titlebar-mint">
                <span>LOCAL-SYMLINK.SH · 推荐</span>
                <button class="cli-copy-btn" type="button" data-copy-text="${esc(quickClone)}">复制</button>
              </div>
              <div class="install-win-body">
                <pre><code>${esc(quickClone)}</code></pre>
                <p class="install-win-note">默认软链到 <code>~/.agents/skills/</code>，修改仓库立即生效；配置与运行数据统一收拢在 <code>~/.agent-skills/</code>。</p>
              </div>
            </div>

            <div class="nb-window">
              <div class="nb-titlebar nb-titlebar-periwinkle">
                <span>OFFICIAL-CLI.SH · 多 AGENT</span>
                <button class="cli-copy-btn" type="button" data-copy-text="${esc(cliInstall)}">复制</button>
              </div>
              <div class="install-win-body">
                <pre><code>${esc(cliInstall)}</code></pre>
                <p class="install-win-note">支持 Claude Code / Codex / Cursor 全局或项目级安装，也可通过 <code>--skill &lt;name&gt;</code> 只装单个能力。</p>
              </div>
            </div>
          </div>

          <div class="docs-tiles">
            ${docTilesHtml}
          </div>
        </div>
      </section>

      ${renderFooter()}
    `;

    // Wire up catalog interactions
    refreshCatalogGrid();

    const searchInput = document.getElementById('catalog-search');
    if (searchInput) {
      searchInput.addEventListener('input', (e) => {
        state.query = e.target.value;
        refreshCatalogGrid();
      });
    }

    const clearBtn = document.getElementById('catalog-clear-btn');
    if (clearBtn) {
      clearBtn.addEventListener('click', () => {
        state.activeCategory = 'all';
        state.query = '';
        if (searchInput) searchInput.value = '';
        refreshCatalogGrid();
      });
    }

    app.querySelectorAll('[data-cat-btn]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.activeCategory = btn.dataset.catBtn;
        refreshCatalogGrid();
      });
    });

    if (scrollToCatalog) {
      const target = document.getElementById('skills-section');
      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
    } else {
      window.scrollTo({ top: 0, behavior: 'instant' });
    }
  };

  const renderSkillDetail = (slug) => {
    const skills = state.data.skills;
    const idx = skills.findIndex((s) => s.name === slug);
    if (idx === -1) {
      renderNotFound(`未找到名为 "${slug}" 的 Skill 档案`);
      return;
    }
    const skill = skills[idx];
    const prev = idx > 0 ? skills[idx - 1] : null;
    const next = idx + 1 < skills.length ? skills[idx + 1] : null;

    document.title = `${skill.name} · ${state.data.meta.siteName}`;
    updateToolbar(
      [
        { label: '← HOME', href: '#/', active: false },
        { label: 'SKILLS.EXE', href: '#/skills', active: false },
        { label: skill.name.toUpperCase(), href: `#/skill/${skill.name}`, active: true },
      ],
      `${skill.category} · 向下阅读完整用法、边界与验证命令`
    );
    state.currentView = 'skill';
    syncFloatingControls();

    const hasToc = skill.toc && skill.toc.length >= 2;
    const tocHtml = hasToc
      ? `<aside class="toc-card" aria-label="本页目录">
          <h3>// 本页目录</h3>
          <ul class="toc-list">
            ${skill.toc
              .map(
                (t) =>
                  `<li class="lvl-${t.level}"><a href="javascript:void(0)" data-scroll-id="${esc(t.id)}">${esc(t.text)}</a></li>`
              )
              .join('')}
          </ul>
        </aside>`
      : '';

    const outputsList = (skill.outputs || [])
      .map((o) => `<li>✓ ${esc(o)}</li>`)
      .join('');

    const navHtml = `
      <div class="next-grid">
        ${
          prev
            ? `<a class="next-card" href="#/skill/${esc(prev.name)}">
                <span class="next-dir">← 上一张卡带 · #${String(prev.index).padStart(2, '0')}</span>
                <strong>${esc(prev.subtitle || prev.name)}</strong>
                <span class="next-sub">${esc(prev.name)}</span>
              </a>`
            : `<a class="next-card" href="#/skills">
                <span class="next-dir">← 返回目录</span>
                <strong>SKILLS.EXE 全部卡带</strong>
                <span class="next-sub">浏览全部 ${skills.length} 个 Skill</span>
              </a>`
        }
        ${
          next
            ? `<a class="next-card align-right" href="#/skill/${esc(next.name)}">
                <span class="next-dir">下一张卡带 · #${String(next.index).padStart(2, '0')} →</span>
                <strong>${esc(next.subtitle || next.name)}</strong>
                <span class="next-sub">${esc(next.name)}</span>
              </a>`
            : `<a class="next-card align-right" href="#/docs/guide">
                <span class="next-dir">延伸阅读 →</span>
                <strong>编写自己的 Skill</strong>
                <span class="next-sub">查看触发边界与评测指南</span>
              </a>`
        }
      </div>`;

    app.innerHTML = `
      <section class="dossier-band bg-ribbed-blue">
        <div class="wrap">
          <div class="dossier-folder">
            <div class="dossier-tab">CASE FILE #${String(skill.index).padStart(2, '0')} · ${esc(skill.categoryCode)}</div>
            <div class="dossier-top">
              <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
                <span class="nb-tag nb-tag-${esc(skill.accent)}">${esc(skill.category)}</span>
                <span class="nb-tag">${skill.scriptCount} 个脚本</span>
                <span class="nb-tag">${skill.refCount} 份参考</span>
              </div>
              <span class="dossier-stamp">VERIFIED SKILL</span>
            </div>

            <div class="dossier-sheet">
              <div class="cartridge-id">${esc(skill.name)}</div>
              <h1>${esc(skill.title)}</h1>
              <p class="dossier-lead">${esc(skill.lead)}</p>

              <div class="dossier-meta-grid">
                <div class="dossier-meta-block">
                  <h3>// 交付产物</h3>
                  <ul class="dossier-checklist">${outputsList}</ul>
                </div>
                <div class="dossier-meta-block">
                  <h3>// 运行环境（COMPATIBILITY）</h3>
                  <p style="margin:0;font-size:13.5px;color:#333;">${esc(skill.compatibility || '见下方依赖与用法说明')}</p>
                </div>
              </div>

              <div class="dossier-install">
                <code>${esc(skill.installCli)}</code>
                <button class="cli-copy-btn" type="button" data-copy-text="${esc(skill.installCli)}">复制单装 CLI</button>
              </div>

              <div class="dossier-actions">
                <a class="nb-btn nb-btn-yellow nb-btn-sm" href="${esc(skill.githubSkill)}" target="_blank" rel="noreferrer">查看 SKILL.md ↗</a>
                <a class="nb-btn nb-btn-sm" href="${esc(skill.githubReadme)}" target="_blank" rel="noreferrer">GitHub README ↗</a>
                <a class="nb-btn nb-btn-mint nb-btn-sm" href="#/skills">← 返回 SKILLS.EXE</a>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section class="editorial-band bg-grey-band">
        <div class="wrap">
          <div class="editorial-layout${hasToc ? '' : ' no-toc'}">
            <article class="editorial-paper prose" id="detail-prose">
              ${skill.html}
            </article>
            ${tocHtml}
          </div>
        </div>
      </section>

      <section class="next-band bg-ribbed-yellow">
        <div class="wrap">
          <span class="ribbon-label">SELECT NEXT CARTRIDGE · 继续探索</span>
          ${navHtml}
        </div>
      </section>

      ${renderFooter()}
    `;

    enhanceProse(app);
    window.scrollTo({ top: 0, behavior: 'instant' });
  };

  const renderDocPage = (slug) => {
    const docs = state.data.docs;
    const idx = docs.findIndex((d) => d.slug === slug);
    const doc = idx >= 0 ? docs[idx] : docs[0];
    const prev = idx > 0 ? docs[idx - 1] : null;
    const next = idx >= 0 && idx + 1 < docs.length ? docs[idx + 1] : null;

    document.title = `${doc.title} · ${state.data.meta.siteName}`;
    updateToolbar(
      [
        { label: '← HOME', href: '#/', active: false },
        { label: 'SKILLS.EXE', href: '#/skills', active: false },
        { label: `DOCS · ${doc.title}`, href: `#/docs/${doc.slug}`, active: true },
      ],
      `${doc.eyebrow} — 源文件来自 ${doc.sourceLabel}`
    );
    state.currentView = 'docs';
    syncFloatingControls();

    const navLinks = docs
      .map(
        (d) =>
          `<a class="docs-nav-link${d.slug === doc.slug ? ' is-active' : ''}" href="#/docs/${esc(d.slug)}">
            <span style="font-family:var(--font-mono);font-size:12px;">${esc(d.num)}</span>
            <span>${esc(d.title)}</span>
          </a>`
      )
      .join('');

    const hasToc = doc.toc && doc.toc.length >= 2;
    const tocInline = hasToc
      ? `<div style="margin-bottom:24px;padding:14px 16px;background:var(--paper);border:1.5px solid #000;border-radius:10px;">
          <p class="section-slash" style="margin:0 0 8px;">// 本页目录</p>
          <div style="display:flex;flex-wrap:wrap;gap:8px;">
            ${doc.toc
              .filter((t) => t.level === 2)
              .map(
                (t) =>
                  `<a class="mini-btn" href="javascript:void(0)" data-scroll-id="${esc(t.id)}">${esc(t.text)}</a>`
              )
              .join('')}
          </div>
        </div>`
      : '';

    app.innerHTML = `
      <section class="docs-band bg-ribbed-orange">
        <div class="wrap">
          <div class="band-header band-header-light" style="margin-bottom:26px;">
            <div>
              <span class="ribbon-label">${esc(doc.num)} · ${esc(doc.eyebrow)}</span>
              <h1>${esc(doc.title)}</h1>
              <p style="color:#fff4e6;">${esc(doc.lead)}</p>
            </div>
            <a class="nb-btn nb-btn-yellow nb-btn-sm" href="${esc(doc.sourceUrl)}" target="_blank" rel="noreferrer">查看 ${esc(doc.sourceLabel)} ↗</a>
          </div>

          <div class="docs-grid">
            <aside class="nb-window docs-nav-window" aria-label="文档目录">
              <div class="nb-titlebar">
                <span>DOCS.EXE</span>
                <span class="nb-dots" aria-hidden="true"><i></i><i></i><i class="is-red"></i></span>
              </div>
              <nav class="docs-nav-list">
                ${navLinks}
                <div style="margin:6px 0;border-top:1.5px dashed #ccc;"></div>
                <a class="docs-nav-link" href="#/skills">
                  <span style="font-family:var(--font-mono);font-size:12px;">⊞</span>
                  <span>Skill 卡带库 (${state.data.meta.skillCount})</span>
                </a>
              </nav>
            </aside>

            <div>
              <article class="editorial-paper prose">
                ${tocInline}
                ${doc.html}
              </article>

              <div class="next-grid" style="margin-top:22px;">
                ${
                  prev
                    ? `<a class="next-card" href="#/docs/${esc(prev.slug)}">
                        <span class="next-dir">← 上一篇</span>
                        <strong>${esc(prev.title)}</strong>
                      </a>`
                    : `<a class="next-card" href="#/">
                        <span class="next-dir">← 返回首页</span>
                        <strong>Agent Skills 主页</strong>
                      </a>`
                }
                ${
                  next
                    ? `<a class="next-card align-right" href="#/docs/${esc(next.slug)}">
                        <span class="next-dir">下一篇 →</span>
                        <strong>${esc(next.title)}</strong>
                      </a>`
                    : `<a class="next-card align-right" href="#/skills">
                        <span class="next-dir">去挑选能力 →</span>
                        <strong>打开 SKILLS.EXE</strong>
                      </a>`
                }
              </div>
            </div>
          </div>
        </div>
      </section>

      ${renderFooter()}
    `;

    enhanceProse(app);
    window.scrollTo({ top: 0, behavior: 'instant' });
  };

  const renderNotFound = (message) => {
    document.title = `未找到 · ${state.data.meta.siteName}`;
    updateToolbar(
      [
        { label: '← HOME', href: '#/', active: false },
        { label: 'ERROR_404.EXE', href: '#/', active: true },
      ],
      '没有找到对应的内容'
    );
    app.innerHTML = `
      <section class="error-stage bg-ribbed-orange">
        <div class="nb-window error-window">
          <div class="nb-titlebar">
            <span>ERROR_404.EXE</span>
            <span class="nb-dots" aria-hidden="true"><i></i><i></i><i class="is-red"></i></span>
          </div>
          <div class="error-body">
            <span class="nb-tag nb-tag-red">NOT FOUND</span>
            <h1>这页拉链崩开了。</h1>
            <p>${esc(message)}</p>
            <div class="error-actions">
              <a class="nb-btn nb-btn-yellow" href="#/">← 回到首页</a>
              <a class="nb-btn" href="#/skills">浏览 SKILLS.EXE</a>
            </div>
          </div>
        </div>
      </section>`;
  };

  const enhanceProse = (container) => {
    container.querySelectorAll('.prose pre').forEach((pre) => {
      if (pre.querySelector('.code-copy-btn')) return;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'code-copy-btn';
      btn.textContent = '复制';
      btn.addEventListener('click', () => {
        const code = pre.querySelector('code');
        copyText((code || pre).innerText.trim(), '代码已复制').then((ok) => {
          if (!ok) return;
          btn.textContent = '已复制';
          window.setTimeout(() => (btn.textContent = '复制'), 1500);
        });
      });
      pre.appendChild(btn);
    });

    container.querySelectorAll('[data-scroll-id]').forEach((link) => {
      link.addEventListener('click', (e) => {
        e.preventDefault();
        const target = document.getElementById(link.dataset.scrollId);
        if (target) target.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    });
  };

  const bindCopyButtons = (container) => {
    container.addEventListener('click', (e) => {
      const cliBtn = e.target.closest('[data-copy-cli]');
      if (cliBtn) {
        e.preventDefault();
        copyText(cliBtn.dataset.copyCli, '单装 CLI 命令已复制');
        return;
      }
      const textBtn = e.target.closest('[data-copy-text]');
      if (textBtn) {
        e.preventDefault();
        copyText(textBtn.dataset.copyText, '命令已复制');
      }
    });
  };

  const route = () => {
    if (!state.data) return;
    setMenuOpen(false);
    const r = parseRoute();
    if (r.view === 'skills') {
      if (r.params.get('cat')) state.activeCategory = r.params.get('cat');
      if (r.params.has('q')) state.query = r.params.get('q') || '';
      renderHome(true);
    } else if (r.view === 'skill') {
      renderSkillDetail(r.slug);
    } else if (r.view === 'docs') {
      renderDocPage(r.slug);
    } else {
      renderHome(false);
    }
  };

  // Global Listeners
  bindCopyButtons(app);
  if (menuOpenBtn) menuOpenBtn.addEventListener('click', () => setMenuOpen(true));
  if (menuCloseBtn) menuCloseBtn.addEventListener('click', () => setMenuOpen(false));
  if (menuModal) {
    menuModal.addEventListener('click', (e) => {
      if (e.target === menuModal) setMenuOpen(false);
    });
  }
  if (menuSearchInput) {
    menuSearchInput.addEventListener('input', (e) => renderMenuSkills(e.target.value));
  }

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && menuModal && !menuModal.hidden) {
      setMenuOpen(false);
      return;
    }
    if (e.key === '/' && !['INPUT', 'TEXTAREA'].includes(document.activeElement?.tagName)) {
      const input = document.getElementById('catalog-search');
      if (input) {
        e.preventDefault();
        input.focus();
      }
    }
  });

  if (backTopBtn) {
    backTopBtn.addEventListener('click', () => {
      window.scrollTo({ top: 0, behavior: 'smooth' });
    });
  }
  window.addEventListener('scroll', syncFloatingControls, { passive: true });

  window.addEventListener('hashchange', route);

  // Boot: fetch single source site-data.json
  fetch('./data/site-data.json')
    .then((res) => {
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return res.json();
    })
    .then((data) => {
      state.data = data;
      renderMenuSkills('');
      route();
    })
    .catch((err) => {
      app.innerHTML = `
        <section class="error-stage bg-ribbed-orange">
          <div class="nb-window error-window">
            <div class="nb-titlebar"><span>BOOT_ERROR.EXE</span></div>
            <div class="error-body">
              <h1>数据加载失败</h1>
              <p>无法读取 <code>data/site-data.json</code>（${esc(err.message)}）。请通过 HTTP 服务或 GitHub Pages 访问本页面。</p>
            </div>
          </div>
        </section>`;
    });
})();
