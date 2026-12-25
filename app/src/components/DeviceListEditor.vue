<template>
  <div class="device-list-editor">
    <template v-for="(device, idx) in devices" :key="'device-' + idx">
      <div class="device-item mb-3">
        <v-row>
          <v-col class="py-1" cols="12" sm="6" md="3">
            <v-text-field
              variant="outlined"
              density="compact"
              hide-details="auto"
              v-model="device.name"
              :label="$t('settings.device_name')"
              type="text"
              maxlength="64"
            ></v-text-field>
          </v-col>
          <v-col class="py-1" cols="12" sm="6" md="2">
            <v-select
              variant="outlined"
              density="compact"
              hide-details="auto"
              v-model="device.type"
              :items="deviceTypes"
              :label="$t('settings.device_type')"
              item-title="text"
            ></v-select>
          </v-col>
          <template v-if="device.type === 'kindle'">
            <v-col class="py-1" cols="12" sm="12" md="6">
              <v-text-field
                variant="outlined"
                density="compact"
                hide-details="auto"
                v-model="device.mailbox"
                :label="$t('settings.device_mailbox')"
                type="email"
                placeholder="user@kindle.com"
              ></v-text-field>
            </v-col>
          </template>
          <template v-else-if="device.type === 'ftp'">
            <v-col class="py-1" cols="12" sm="6" md="3">
              <v-text-field
                variant="outlined"
                density="compact"
                hide-details="auto"
                v-model="device.ip"
                :label="$t('settings.device_ip')"
                type="text"
                placeholder="192.168.1.100"
              ></v-text-field>
            </v-col>
            <v-col class="py-1" cols="12" sm="6" md="2">
              <v-text-field
                variant="outlined"
                density="compact"
                hide-details="auto"
                v-model.number="device.port"
                :label="$t('settings.device_port')"
                type="number"
                placeholder="21"
              ></v-text-field>
            </v-col>
          </template>
          <template v-else>
            <v-col class="py-1" cols="12" sm="6" md="2">
              <v-text-field
                variant="outlined"
                density="compact"
                hide-details="auto"
                v-model="device.ip"
                :label="$t('settings.device_ip')"
                type="text"
                placeholder="192.168.1.100"
              ></v-text-field>
            </v-col>
            <v-col class="py-1" cols="12" sm="6" md="2">
              <v-text-field
                variant="outlined"
                density="compact"
                hide-details="auto"
                v-model.number="device.port"
                :label="$t('settings.device_port')"
                type="number"
                placeholder="8080"
              ></v-text-field>
            </v-col>
            <v-col class="py-1" cols="12" sm="6" md="2">
              <v-select
                variant="outlined"
                density="compact"
                hide-details="auto"
                v-model="device.schema"
                :items="deviceSchemas"
                :label="$t('settings.device_schema')"
                item-title="text"
              ></v-select>
            </v-col>
          </template>
          <v-col
            class="py-1 device-delete-col"
            cols="12"
            sm="auto"
            align-self="center"
          >
            <div class="device-delete-wrap">
              <v-btn
                icon
                size="small"
                :aria-label="$t('common.delete')"
                @click="removeDevice(idx)"
                variant="text"
              >
                <v-icon>mdi-delete</v-icon>
              </v-btn>
            </div>
          </v-col>
        </v-row>
        <v-row v-if="device.type === 'ftp'">
          <v-col class="d-none d-md-block py-1" md="3"></v-col>
          <v-col class="py-1" cols="12" sm="6" md="2">
            <v-text-field
              variant="outlined"
              density="compact"
              hide-details="auto"
              v-model="device.ftp_username"
              :label="$t('settings.device_ftp_username')"
              type="text"
              autocomplete="off"
              :placeholder="$t('book.ftpAnonymousHint')"
            ></v-text-field>
          </v-col>
          <v-col class="py-1" cols="12" sm="6" md="2">
            <v-text-field
              variant="outlined"
              density="compact"
              hide-details="auto"
              v-model="device.ftp_password"
              :label="$t('settings.device_ftp_password')"
              type="password"
              autocomplete="new-password"
            ></v-text-field>
          </v-col>
          <v-col class="py-1" cols="12" sm="6" md="3">
            <v-text-field
              variant="outlined"
              density="compact"
              hide-details="auto"
              v-model="device.ftp_path"
              :label="$t('settings.device_ftp_path')"
              type="text"
              placeholder="/books"
            ></v-text-field>
          </v-col>
        </v-row>
      </div>
    </template>

    <v-row>
      <v-col align="center">
        <v-btn color="primary" class="device-add-btn" @click="addDevice">
          <v-icon>mdi-plus</v-icon>{{ $t("settings.add") }}
        </v-btn>
      </v-col>
    </v-row>
  </div>
</template>

<script>
export default {
  name: "DeviceListEditor",
  props: {
    modelValue: { type: Array, default: () => [] },
    deviceTypes: { type: Array, default: () => [] },
    deviceSchemas: { type: Array, default: () => ["http", "https"] },
  },
  computed: {
    devices() {
      return Array.isArray(this.modelValue) ? this.modelValue : [];
    },
  },
  methods: {
    addDevice() {
      this.$emit("update:modelValue", [
        ...this.devices,
        {
          name: this.$t("settings.default_reader_name"),
          type: "duokan",
          ip: "",
          port: 12121,
          schema: "http",
          mailbox: "",
        },
      ]);
    },
    removeDevice(idx) {
      const next = this.devices.slice();
      next.splice(idx, 1);
      this.$emit("update:modelValue", next);
    },
  },
};
</script>

<style scoped>
.device-item {
  border: 1.5px dashed var(--at-border-strong);
  border-radius: var(--at-radius-sm);
  padding: 15px 4px 15px;
}

.device-delete-wrap {
  display: flex;
  justify-content: center;
}

@media (max-width: 599.98px) {
  .device-item {
    padding: 12px;
  }

  .device-item :deep(.v-col.py-1) {
    padding-top: 6px !important;
    padding-bottom: 6px !important;
  }

  .device-delete-wrap {
    justify-content: flex-end;
  }

  .device-delete-wrap :deep(.v-btn) {
    width: 44px;
    height: 44px;
  }
}
</style>
