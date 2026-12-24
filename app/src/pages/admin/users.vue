<template>
    <v-card>
        <v-card-title>
            {{ $t('admin.users.title') }}
            <v-btn color="primary" @click="showAddUserDialog = true" class="ml-4">
                <v-icon start>mdi-account-plus</v-icon>
                {{ $t('admin.users.add_user') }}
            </v-btn>
        </v-card-title>
        <v-card-actions class="pa-4 flex-wrap">
            <v-btn
                color="primary"
                class="rounded-btn flex-shrink-0"
                :disabled="selected.length === 0"
                @click="openBatchPermissionDialog"
            >
                <v-icon start size="small">mdi-shield-account</v-icon>
                {{ $t('admin.users.batch_set_permissions') }}
            </v-btn>
            <span v-if="selected.length" class="batch-selected-count mx-2">
                {{ $t('admin.users.batch_selected', { count: selected.length }) }}
            </span>
            <v-text-field
                v-model="searchKeyword"
                :placeholder="$t('admin.users.search_placeholder')"
                :aria-label="$t('admin.users.search_placeholder')"
                :maxlength="20"
                density="compact"
                variant="outlined"
                hide-details
                append-inner-icon="mdi-magnify"
                class="user-search-field ml-3"
                @keydown.enter.prevent="onSearchEnter"
                @click:append-inner="applySearch"
            ></v-text-field>
        </v-card-actions>
        <v-data-table-server
            v-model="selected"
            :headers="headers"
            :items="items"
            v-model:options="options"
            :items-length="total"
            :loading="loading"
            :items-per-page="10"
            :items-per-page-options="[10, 50, 100, 500, 1000]"
            item-value="id"
            show-select
            :expanded="expandedItems"
            class="elevation-1"
        >
            <template v-slot:item.total_reading_seconds="{ item }">
                {{ (item.total_reading_seconds / 3600).toFixed(1) }}
            </template>
            <template v-slot:item.download_quota="{ item }">
                {{ item.download_quota_used || 0 }}/{{ item.download_quota_limit ? item.download_quota_limit : '∞' }}
            </template>
            <template v-slot:item.detail="{ item }">
                <div>
                    <span v-if="item.extra.upload_history_count"> {{ $t('admin.users.upload_cnt', { count: item.extra.upload_history_count }) }} </span>
                </div>
                <v-btn size="small" color="primary" class="rounded-btn" @click="toggleStatsDetail(item)">
                    {{ expandedUserId === item.id ? $t('admin.users.collapse_detail') : $t('admin.users.expand_detail') }}
                </v-btn>
            </template>
            <template v-slot:expanded-item="{ headers, item }">
                <td :colspan="headers.length + 1" v-if="expandedUserId === item.id">
                    <div class="user-detail-banner">
                        <div class="user-detail-item">
                            <div class="user-detail-label">{{ $t('admin.users.provider') }}</div>
                            <div class="user-detail-value">{{ item.provider }}</div>
                        </div>
                        <div class="user-detail-item">
                            <div class="user-detail-label">{{ $t('admin.users.create_time') }}</div>
                            <div class="user-detail-value">{{ splitDateTime(item.create_time).date }} {{ splitDateTime(item.create_time).time }}</div>
                        </div>
                        <div class="user-detail-item">
                            <div class="user-detail-label">{{ $t('admin.users.access_time') }}</div>
                            <div class="user-detail-value">{{ splitDateTime(item.access_time).date }} {{ splitDateTime(item.access_time).time }}</div>
                        </div>
                        <div class="user-detail-item">
                            <div class="user-detail-label">{{ $t('admin.users.login_ip') }}</div>
                            <div class="user-detail-value">{{ item.extra.login_ip }}</div>
                        </div>
                    </div>
                    <reading-stats-banner :uid="item.id" :show-title="false" />
                </td>
            </template>
            <template v-slot:item.actions="{ item }">
                <v-menu location="bottom end">
                    <template v-slot:activator="{ props }">
                        <v-btn color="#1B813E" class="text-white rounded-btn" size="small" v-bind="props">{{ $t('admin.users.modify_permissions') }} <v-icon size="small">mdi-dots-vertical</v-icon></v-btn>
                    </template>
                    <v-list density="compact">
                        <template v-for="perm in permissions">
                            <v-list-item :key="'disable-' + perm.name" v-if="item[perm.name]">
                                <v-list-item-title>
                                    <v-icon color="success">mdi-account-check</v-icon> {{ $t('admin.users.allowed', { permission: perm.text }) }}
                                </v-list-item-title>
                                <template #append>
                                    <v-btn
                                        variant="text" size="small"
                                        color="error"
                                        @click="
                                            setuser(item.id, { permission: perm.code.toUpperCase() });
                                            item[perm.name] = !item[perm.name];
                                        "
                                    >
                                        {{ $t('admin.users.disable') }}
                                    </v-btn>
                                </template>
                            </v-list-item>
                            <v-list-item :key="'enable-' + perm.name" v-else>
                                <v-list-item-title
                                    ><v-icon color="danger">mdi-account-remove</v-icon> {{ $t('admin.users.prohibited', { permission: perm.text }) }}
                                </v-list-item-title>
                                <template #append>
                                    <v-btn
                                        variant="text" size="small"
                                        color="primary"
                                        @click="
                                            setuser(item.id, { permission: perm.code.toLowerCase() });
                                            item[perm.name] = !item[perm.name];
                                        "
                                    >
                                        {{ $t('admin.users.enable') }}
                                    </v-btn>
                                </template>
                            </v-list-item>
                        </template>
                    </v-list>
                </v-menu>
                <v-btn size="small" color="primary" class="text-white rounded-btn" @click="openReadingRangeDialog(item)" v-if="allowReadRangeSetting">{{ $t('admin.users.set_reading_range') }}</v-btn>
                <v-btn size="small" color="#1B813E" class="text-white rounded-btn" v-if="enableDownloadQuota" @click="openDownloadQuotaMenu(item, $event)">{{ $t('admin.users.set_download_quota') }}</v-btn>
                <v-menu
                    v-if="enableDownloadQuota"
                    v-model="item._quotaMenuOpen"
                    :target="quotaMenuTarget"
                    location="bottom end"
                    :close-on-content-click="false"
                >
                    <v-card min-width="300">
                        <v-card-text class="pb-0">
                            <v-form :ref="'downloadQuotaForm-' + item.id">
                                <v-text-field
                                    v-model.number="item._quotaEditValue"
                                    :label="$t('admin.users.download_quota_label')"
                                    type="number"
                                    min="-1"
                                    max="1000"
                                    :rules="[rules.downloadQuota]"
                                    autofocus
                                    class="quota-input"
                                ></v-text-field>
                            </v-form>
                        </v-card-text>
                        <v-card-actions>
                            <v-spacer></v-spacer>
                            <v-btn variant="text" @click="item._quotaMenuOpen = false">{{ $t('admin.users.cancel') }}</v-btn>
                            <v-btn color="primary" @click="saveDownloadQuota(item)" :loading="savingDownloadQuota">{{ $t('admin.users.save') }}</v-btn>
                        </v-card-actions>
                    </v-card>
                </v-menu>
                <v-menu location="bottom end">
                    <template v-slot:activator="{ props }">
                        <v-btn color="primary" class="rounded-btn" size="small" v-bind="props">{{ $t('admin.users.account_management') }} <v-icon size="small">mdi-dots-vertical</v-icon></v-btn>
                    </template>
                    <v-list density="compact">
                        <v-list-item
                            v-if="!item.is_active"
                            @click="
                                setuser(item.id, { active: true });
                                item.is_active = true;
                            "
                        >
                            <v-list-item-title> {{ $t('admin.users.activate_account') }} </v-list-item-title>
                        </v-list-item>
                        <v-list-item
                            v-if="item.is_admin"
                            @click="
                                setuser(item.id, { admin: false });
                                item.is_admin = !item.is_admin;
                            "
                        >
                            <v-list-item-title> {{ $t('admin.users.remove_admin') }} </v-list-item-title>
                        </v-list-item>
                        <v-list-item
                            v-else
                            @click="
                                setuser(item.id, { admin: true });
                                item.is_admin = item.is_admin = !item.is_admin;
                            "
                        >
                            <v-list-item-title> {{ $t('admin.users.set_admin') }} </v-list-item-title>
                        </v-list-item>
                        <v-list-item
                            v-if="item.allow_review === false"
                            @click="
                                setuser(item.id, { allow_review: true });
                                item.allow_review = true;
                            "
                        >
                            <v-list-item-title> {{ $t('admin.users.unban_review') }} </v-list-item-title>
                        </v-list-item>
                        <v-list-item
                            v-else
                            @click="
                                setuser(item.id, { allow_review: false });
                                item.allow_review = false;
                            "
                        >
                            <v-list-item-title> {{ $t('admin.users.ban_review') }} </v-list-item-title>
                        </v-list-item>
                        <v-list-item
                            @click="openChangePasswordDialog(item)"
                        >
                            <v-list-item-title> {{ $t('admin.users.change_password') }} </v-list-item-title>
                        </v-list-item>
                        <v-list-item
                            @click="
                                setuser(item.id, { delete: item.username });
                                getDataFromApi()
                            "
                        >
                            <v-list-item-title> {{ $t('admin.users.delete_user') }} </v-list-item-title>
                        </v-list-item>
                    </v-list>
                </v-menu>
            </template>
        </v-data-table-server>

        <!-- Reading Range Dialog -->
        <reading-range-dialog
            ref="readingRangeDialog"
            :saving="savingReadingRange"
            @save="saveReadingRange"
        ></reading-range-dialog>

        <!-- Change Password Dialog -->
        <AppDialog
            v-model="showChangePasswordDialog"
            type="action"
            :title="$t('admin.users.change_password_dialog_title')"
            max-width="420px"
            dismiss-icon
            :confirm-text="$t('admin.users.change_password_save')"
            :confirm-loading="changingPassword"
            @dismiss="closeChangePasswordDialog"
            @confirm="submitChangePassword"
        >
            <v-form ref="changePasswordForm" @submit.prevent="submitChangePassword">
                <v-text-field
                    v-model="changePassword.password"
                    :label="$t('admin.users.new_password')"
                    type="password"
                    prepend-inner-icon="mdi-lock"
                    autocomplete="new-password"
                    :rules="[rules.pass]"
                    required
                ></v-text-field>
                <v-text-field
                    v-model="changePassword.password2"
                    :label="$t('admin.users.confirm_new_password')"
                    type="password"
                    prepend-inner-icon="mdi-lock-outline"
                    autocomplete="new-password2"
                    :rules="[validateChangePassword]"
                    required
                ></v-text-field>
            </v-form>
            <v-alert v-if="changePasswordError" type="error" class="mt-2">{{ changePasswordError }}</v-alert>
        </AppDialog>

        <!-- Add User Dialog -->
        <AppDialog
            v-model="showAddUserDialog"
            type="action"
            :title="$t('admin.users.add_user')"
            max-width="500px"
            dismiss-icon
            :confirm-text="$t('admin.users.add')"
            :confirm-loading="addingUser"
            @dismiss="closeAddUserDialog"
            @confirm="addUser"
        >
            <v-form ref="addUserForm" @submit.prevent="addUser">
                <v-text-field
                    required
                    prepend-inner-icon="mdi-account"
                    v-model="newUser.username"
                    :label="$t('admin.users.username')"
                    type="text"
                    autocomplete="new-username"
                    :rules="[rules.user]"
                ></v-text-field>
                <v-text-field
                    required
                    prepend-inner-icon="mdi-lock"
                    v-model="newUser.password"
                    :label="$t('admin.users.password')"
                    type="password"
                    autocomplete="new-password"
                    :rules="[rules.pass]"
                ></v-text-field>
                <v-text-field
                    required
                    prepend-inner-icon="mdi-lock"
                    v-model="newUser.password2"
                    :label="$t('admin.users.confirm_password')"
                    type="password"
                    autocomplete="new-password2"
                    :rules="[validatePassword]"
                ></v-text-field>
                <v-text-field
                    required
                    prepend-inner-icon="mdi-account-outline"
                    v-model="newUser.nickname"
                    :label="$t('admin.users.nickname')"
                    type="text"
                    autocomplete="new-nickname"
                    :rules="[rules.nick]"
                ></v-text-field>
                <v-text-field
                    required
                    prepend-inner-icon="mdi-email"
                    v-model="newUser.email"
                    :label="$t('admin.users.email')"
                    type="text"
                    autocomplete="new-email"
                    :rules="[rules.email]"
                ></v-text-field>
            </v-form>
            <v-alert v-if="addUserError" type="error">{{ addUserError }}</v-alert>
        </AppDialog>

        <!-- Batch Permissions Dialog -->
        <AppDialog
            v-model="showBatchPermissionDialog"
            type="action"
            :title="$t('admin.users.batch_permission_dialog_title')"
            max-width="360px"
            dismiss-icon
            :confirm-text="$t('admin.users.save')"
            :confirm-loading="savingBatchPermissions"
            @dismiss="closeBatchPermissionDialog"
            @confirm="submitBatchPermissions"
        >
            <div class="batch-permission-hint">{{ $t('admin.users.batch_permission_hint') }}</div>
            <v-checkbox
                v-for="perm in batchPermissions"
                :key="perm.name"
                v-model="perm.allow"
                :indeterminate="perm.mixed"
                :label="perm.text"
                density="compact"
                hide-details
                class="batch-permission-checkbox"
                @update:model-value="perm.mixed = false"
            ></v-checkbox>
        </AppDialog>
    </v-card>
</template>

<script>
import ReadingStatsBanner from '~/components/ReadingStatsBanner.vue';
import ReadingRangeDialog from '~/components/ReadingRangeDialog.vue';

export default {
    components: { ReadingStatsBanner, ReadingRangeDialog },
    data: () => ({
        page: 1,
        items: [],
        total: 0,
        loading: true,
        expandedUserId: null,
        options: {},
        baseHeaders: [],
        permissions: [],
        selected: [],
        searchKeyword: "",
        showBatchPermissionDialog: false,
        savingBatchPermissions: false,
        batchPermissions: [],
        enableDownloadQuota: false,
        showAddUserDialog: false,
        addingUser: false,
        addUserError: "",
        // Reading range dialog
        savingReadingRange: false,
        readingRangeUserId: null,
        allowReadRangeSetting: false,
        // Download quota menu (open state & edit value live per-row on each item, see getDataFromApi)
        savingDownloadQuota: false,
        quotaMenuTarget: null,
        // Change password dialog
        showChangePasswordDialog: false,
        changingPassword: false,
        changePasswordUserId: null,
        changePasswordError: "",
        changePassword: { password: "", password2: "" },
        newUser: {
            username: "",
            password: "",
            password2: "",
            nickname: "",
            email: ""
        },
        rules: {
            user: v => ( 20 >= v.length && v.length >= 3) || '3 ~ 20 字符',
            pass: v => ( 20 >= v.length && v.length >= 6) || '6 ~ 20 字符',
            nick: v => v.length >= 2 || '最少2个字符',
            email: function (email) {
                var re = /^(([^<>()[\]\\.,;:\s@"]+(\.[^<>()[\]\\.,;:\s@"]+)*)|(".+"))@((\[[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\])|(([a-zA-Z\-0-9]+\.)+[a-zA-Z]{2,}))$/;
                return re.test(email) || "错误的邮箱格式";
            },
            downloadQuota: v => (Number.isInteger(v) && v >= -1 && v <= 1000) || '-1 ~ 1000 的整数',
        },
    }),
    created() {
        this.baseHeaders = [
            { title: this.$t('admin.users.id'), sortable: true, key: "id", width: 80 },
            { title: this.$t('admin.users.username'), sortable: true, key: "username" },
            { title: this.$t('admin.users.nickname'), sortable: false, key: "name" },
            { title: this.$t('admin.users.email'), sortable: true, key: "email" },
            { title: this.$t('admin.users.total_reading_hours'), sortable: true, key: "total_reading_seconds" },
            { title: this.$t('admin.users.download_count'), sortable: true, key: "download_count" },
            { title: this.$t('admin.users.download_quota'), sortable: false, key: "download_quota" },
            { title: this.$t('admin.users.push_count'), sortable: true, key: "push_count" },
            { title: this.$t('admin.users.detail'), sortable: false, key: "detail" },
            { title: this.$t('admin.users.actions'), sortable: false, key: "actions" },
        ];

        this.permissions = [
            { code: "l", name: "can_login", text: this.$t('admin.users.login') },
            { code: "u", name: "can_upload", text: this.$t('admin.users.upload') },
            { code: "s", name: "can_save", text: this.$t('admin.users.download') },
            { code: "e", name: "can_edit", text: this.$t('admin.users.edit') },
            { code: "d", name: "can_delete", text: this.$t('admin.users.delete') },
            { code: "p", name: "can_push", text: this.$t('admin.users.push') },
            { code: "r", name: "can_read", text: this.$t('admin.users.read') },
        ];
    },
    watch: {
        options: {
            handler() {
                this.getDataFromApi();
            },
            deep: true,
        },
    },
    mounted() {
        this.getDataFromApi();
    },
    computed: {
        pageCount: function () {
            return parseInt(this.total / 20);
        },
        expandedItems() {
            return this.items.filter((i) => i.id === this.expandedUserId);
        },
        headers() {
            return this.baseHeaders.filter((h) => h.key !== "download_quota" || this.enableDownloadQuota);
        },
        selectedIds() {
            return this.selected;
        },
    },
    methods: {
        applySearch() {
            const keyword = (this.searchKeyword || "").trim().slice(0, 20);
            this.searchKeyword = keyword;
            if (this.options.page !== 1) {
                this.options.page = 1;
            } else {
                this.getDataFromApi();
            }
        },
        onSearchEnter(e) {
            if (e && e.isComposing) return;
            this.applySearch();
        },
        openBatchPermissionDialog() {
            if (!this.selected.length) return;
            const selectedSet = new Set(this.selected);
            const users = this.items.filter((u) => selectedSet.has(u.id));
            this.batchPermissions = this.permissions.map((p) => {
                const allowedCount = users.filter((u) => u[p.name]).length;
                return {
                    name: p.name,
                    text: p.text,
                    allow: allowedCount > 0,
                    mixed: allowedCount > 0 && allowedCount < users.length,
                };
            });
            this.showBatchPermissionDialog = true;
        },
        closeBatchPermissionDialog() {
            this.showBatchPermissionDialog = false;
            this.batchPermissions = [];
        },
        submitBatchPermissions() {
            if (!this.selected.length || !this.batchPermissions.length) return;
            const permissions = {};
            this.batchPermissions.forEach((p) => {
                permissions[p.name] = p.allow;
            });
            this.savingBatchPermissions = true;
            this.$backend("/admin/users/batch_permissions", {
                body: JSON.stringify({ ids: this.selectedIds, permissions }),
                method: "POST",
            })
            .then((rsp) => {
                if (rsp.err !== "ok") {
                    this.$alert("error", rsp.msg);
                    return;
                }
                this.$alert("success", rsp.msg || this.$t('admin.users.batch_permission_save_ok'));
                this.closeBatchPermissionDialog();
                this.selected = [];
                this.getDataFromApi();
            })
            .finally(() => {
                this.savingBatchPermissions = false;
            });
        },
        splitDateTime(value) {
            if (!value) {
                return { date: "", time: "" };
            }
            const [date, time = ""] = value.split(" ");
            return { date, time };
        },
        toggleStatsDetail(item) {
            this.expandedUserId = this.expandedUserId === item.id ? null : item.id;
        },
        openReadingRangeDialog(item) {
            this.readingRangeUserId = item.id;
            this.$refs.readingRangeDialog.open({
                mode: item.read_limit || 0,
                categories: item.limit_categories || "",
                tags: item.limit_tags || "",
            });
        },
        saveReadingRange(range) {
            this.savingReadingRange = true;
            const payload = {
                id: this.readingRangeUserId,
                read_limit: range.mode,
                limit_categories: range.categories,
                limit_tags: range.tags,
            };
            this.$backend("/admin/users", {
                body: JSON.stringify(payload),
                method: "POST",
            })
            .then(rsp => {
                if (rsp.err !== "ok") {
                    this.$alert("error", rsp.msg);
                } else {
                    this.$alert("success", this.$t('admin.users.reading_range_save_ok'));
                    this.$refs.readingRangeDialog.close();
                    // Update local item to reflect saved state
                    const user = this.items.find(u => u.id === this.readingRangeUserId);
                    if (user) {
                        user.read_limit = payload.read_limit;
                        user.limit_categories = payload.limit_categories;
                        user.limit_tags = payload.limit_tags;
                    }
                }
            })
            .finally(() => { this.savingReadingRange = false; });
        },
        openDownloadQuotaMenu(item, event) {
            this.quotaMenuTarget = event.currentTarget;
            // 每次打开都重置为服务端当前值，避免上次未保存的修改残留
            item._quotaEditValue = item.download_daily_quota ?? -1;
            item._quotaMenuOpen = true;
            this.$nextTick(() => {
                const form = this.$refs['downloadQuotaForm-' + item.id];
                if (form) form.resetValidation();
            });
        },
        async saveDownloadQuota(item) {
            const form = this.$refs['downloadQuotaForm-' + item.id];
            if (form) {
                const { valid } = await form.validate();
                if (!valid) return;
            }
            this.savingDownloadQuota = true;
            this.$backend("/admin/users", {
                body: JSON.stringify({ id: item.id, download_daily_quota: item._quotaEditValue }),
                method: "POST",
            })
            .then(rsp => {
                if (rsp.err !== "ok") {
                    this.$alert("error", rsp.msg);
                } else {
                    this.$alert("success", this.$t('admin.users.download_quota_save_ok'));
                    item._quotaMenuOpen = false;
                    this.getDataFromApi();
                }
            })
            .finally(() => { this.savingDownloadQuota = false; });
        },
        validatePassword: function(v) {
            if ( v.length < 6 ) {
                return '最少6个字符';
            }
            return v == this.newUser.password || "密码不匹配";
        },
        openChangePasswordDialog(item) {
            this.changePasswordUserId = item.id;
            this.changePassword = { password: "", password2: "" };
            this.changePasswordError = "";
            this.showChangePasswordDialog = true;
            this.$nextTick(() => {
                if (this.$refs.changePasswordForm) this.$refs.changePasswordForm.resetValidation();
            });
        },
        closeChangePasswordDialog() {
            this.showChangePasswordDialog = false;
            this.changePasswordError = "";
            this.changePassword = { password: "", password2: "" };
            if (this.$refs.changePasswordForm) this.$refs.changePasswordForm.resetValidation();
        },
        validateChangePassword(v) {
            if (v.length < 6) return '最少6个字符';
            return v === this.changePassword.password || this.$t('admin.users.password_mismatch');
        },
        async submitChangePassword() {
            const { valid } = await this.$refs.changePasswordForm.validate();
            if (!valid) return;
            this.changingPassword = true;
            this.changePasswordError = "";
            this.$backend("/admin/users", {
                body: JSON.stringify({ id: this.changePasswordUserId, password: this.changePassword.password }),
                method: "POST",
            })
            .then(rsp => {
                if (rsp.err !== "ok") {
                    this.changePasswordError = rsp.msg;
                } else {
                    this.$alert("success", this.$t('admin.users.change_password_ok'));
                    this.closeChangePasswordDialog();
                }
            })
            .finally(() => { this.changingPassword = false; });
        },
        closeAddUserDialog() {
            this.showAddUserDialog = false;
            this.addUserError = "";
            this.newUser = {
                username: "",
                password: "",
                password2: "",
                nickname: "",
                email: ""
            };
            if (this.$refs.addUserForm) {
                this.$refs.addUserForm.resetValidation();
            }
        },
        async addUser() {
            const { valid } = await this.$refs.addUserForm.validate();
            if (!valid) {
                return false;
            }

            this.addingUser = true;
            this.addUserError = "";

            var data = new URLSearchParams();
            data.append('username', this.newUser.username);
            data.append('password', this.newUser.password);
            data.append('nickname', this.newUser.nickname);
            data.append('email', this.newUser.email);

            this.$backend('/user/new', {
                method: 'POST',
                body: data,
            })
            .then(rsp => {
                if (rsp.err != 'ok') {
                    this.addUserError = rsp.msg;
                } else {
                    this.closeAddUserDialog();
                    this.getDataFromApi(); // 刷新用户列表
                    this.$alert("success", rsp.msg || "用户添加成功");
                }
            })
            .finally(() => {
                this.addingUser = false;
            });
        },
        getDataFromApi() {
            this.loading = true;
            this.expandedUserId = null;
            const { sortBy, page, itemsPerPage } = this.options;
            const sortItem = Array.isArray(sortBy) ? sortBy[0] : sortBy;
            const sort = typeof sortItem === "string" ? sortItem : sortItem?.key;
            const desc = sortItem && typeof sortItem === "object"
                ? sortItem.order === "desc"
                : this.options.sortDesc;

            var data = new URLSearchParams();
            if (page != undefined) {
                data.append("page", page);
            }
            if (sort != undefined) data.append("sort", sort);
            if (desc != undefined) data.append("desc", desc);
            if (itemsPerPage != undefined) {
                data.append("num", itemsPerPage);
            }
            if (this.searchKeyword) {
                data.append("search", this.searchKeyword);
            }
            this.$backend("/admin/users?" + data.toString())
                .then((rsp) => {
                    if (rsp.err != "ok") {
                        this.items = [];
                        this.total = 0;
                        alert(rsp.msg);
                        return false;
                    }
                    this.items = (rsp.users.items || []).map((u) => ({
                        ...u,
                        _quotaMenuOpen: false,
                        _quotaEditValue: u.download_daily_quota ?? -1,
                    }));
                    this.total = rsp.users.total;
                    this.allowReadRangeSetting = rsp.settings?.allow_read_range_setting || false;
                    this.enableDownloadQuota = rsp.settings?.enable_download_quota || false;
                })
                .finally(() => {
                    this.loading = false;
                });
        },
        setuser(uid, action) {
            action.id = uid;
            this.$backend("/admin/users", {
                body: JSON.stringify(action),
                method: "POST",
            }).then((rsp) => {
                if (rsp.err != "ok") {
                    this.$alert("error", rsp.msg);
                }
            });
        },
    },
};
</script>

<style scoped>
.v-application .v-btn.rounded-btn:not(.v-btn--round):not(.v-btn--icon) {
    border-radius: 6px !important;
}
.user-detail-banner {
    display: grid;
    grid-template-columns: 1fr 1fr;
    grid-template-rows: 1fr 1fr;
    gap: 12px;
    padding: 12px 16px;
    margin: 8px 0 16px;
}
.user-detail-label {
    font-size: 12px;
}
.user-detail-value {
    font-size: 14px;
    font-weight: 500;
}
.quota-input :deep(.v-label) {
    line-height: 1.2;
}
.quota-input :deep(.v-input__control) {
    margin-top: 12px;
}
.user-search-field {
    max-width: 260px;
    min-width: 200px;
}
.batch-selected-count {
    font-size: 13px;
    opacity: 0.7;
}
.batch-permission-hint {
    font-size: 12px;
    line-height: 1.4;
    opacity: 0.7;
    margin-bottom: 8px;
}
.batch-permission-checkbox {
    margin-top: 0;
}
.batch-permission-checkbox :deep(.v-label) {
    font-size: 14px;
}
</style>
