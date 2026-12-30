const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');
const Vue = require('vue');
const VueI18n = require('vue-i18n');

Vue.use(VueI18n);

// 只运行页面逻辑，不挂载 DOM，不访问真实书库或浏览器存储。
function createPage() {
  const source = fs.readFileSync(require.resolve('../src/pages/admin/toolbox.vue'), 'utf8');
  const script = source.split('<script>')[1].split('</script>')[0];
  const storage = new Map();
  const localStorage = {
    getItem: key => storage.get(key),
    setItem: (key, value) => storage.set(key, value),
  };
  const component = vm.runInNewContext(script.replace('export default', 'const page =') + '\npage', { localStorage });
  const messages = {};
  for (const locale of ['zh', 'zh-TW', 'en']) messages[locale] = require('../locales/' + locale + '.json');
  const i18n = new VueI18n({ locale: 'en', fallbackLocale: 'zh', messages });
  const page = new Vue({ ...component, i18n, created() {} });
  page.$store = Vue.observable({ state: { sys: { modules: { audio: true } } } });
  return page;
}

test('内置卡片切换语言并保留置顶顺序、音频过滤和覆盖版本文案', async () => {
  const page = createPage();
  const tool = { type: 'builtin', source: 'bundled', name: '原名', description: '原简介' };
  page.tools = [
    { ...tool, id: 'mimo_tts' },
    { ...tool, id: 'epub_merge' },
    { ...tool, id: 'author_clean', source: 'dev' },
    { ...tool, id: 'unknown' },
  ];
  page.togglePin(page.sortedTools.find(t => t.id === 'epub_merge'));
  page.togglePin(page.sortedTools.find(t => t.id === 'mimo_tts'));
  page.pinnedIds = [];
  page.loadPinned();
  for (const locale of ['en', 'zh-TW', 'zh', 'en']) {
    page.$i18n.locale = locale;
    await Vue.nextTick();
    const cards = page.sortedTools;
    assert.equal(cards[0].id, 'mimo_tts');
    assert.equal(cards[1].name, page.$t('epubMerge.title'));
    assert.equal(cards[1].description, page.$t('epubMerge.description'));
    assert.equal(cards[2], page.tools[2]);
    assert.equal(cards[3], page.tools[3]);
    assert.equal(page.tools[1].name, tool.name);
  }
  page.$store.state.sys.modules.audio = false;
  assert.equal(page.sortedTools.length, 3);
  assert.equal(page.sortedTools[0].id, 'epub_merge');
  page.$store.state.sys.modules.audio = true;
  page.togglePin(page.sortedTools[0]);
  assert.equal(page.sortedTools[0].id, 'epub_merge');
  page.$destroy();
});

test('外部工具开关刷新列表，成功提示跟随界面语言，保留服务端错误', async () => {
  const page = createPage();
  const tool = { id: 'demo', type: 'tool', source: 'store', name: 'Demo', status: 'enabled' };
  const alerts = [];
  page.$alert = (...args) => alerts.push(args);
  page.$backend = async (path) => {
    if (path === '/toolbox/list?include_disabled=1') return { err: 'ok', tools: [{ ...tool }] };
    if (path === '/toolbox/store/index') return { err: 'ok', tools: [] };
    assert.equal(path, '/toolbox/demo/disable');
    tool.status = 'disabled';
    return { err: 'ok', msg: '已禁用' };
  };
  await page.fetchList();
  assert.equal(page.sortedTools[0], page.tools[0]);
  await page.toggleEnabled(page.sortedTools[0]);
  assert.equal(page.tools[0].status, 'disabled');
  assert.deepEqual(alerts.pop(), ['success', 'Disabled']);
  page.$backend = async () => ({ err: 'failure', msg: '原始错误' });
  await page.toggleEnabled(page.sortedTools[0]);
  assert.deepEqual(alerts.pop(), ['error', '原始错误']);
  assert.equal(page.tools[0].status, 'disabled');
  page.$destroy();
});
