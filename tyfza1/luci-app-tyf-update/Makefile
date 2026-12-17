# SPDX-License-Identifier: GPL-2.0-only
include $(TOPDIR)/rules.mk
PKG_NAME:=luci-app-tyf-update
PKG_VERSION:=1.1.0
PKG_RELEASE:=1
PKG_LICENSE:=GPL-2.0-only
include $(INCLUDE_DIR)/package.mk

define Package/luci-app-tyf-update
  SECTION:=luci
  CATEGORY:=LuCI
  SUBMENU:=3. Applications
  TITLE:=Personal release updates for RTL9617C devices
  DEPENDS:=+luci-mod-system +curl +ca-bundle +jsonfilter +rpcd-mod-file
  PKGARCH:=all
endef

define Package/luci-app-tyf-update/conffiles
/etc/config/tyfupdate
endef

define Build/Compile
endef

define Package/luci-app-tyf-update/install
	$(INSTALL_DIR) $(1)/usr/libexec $(1)/etc/config $(1)/usr/share/rpcd/acl.d
	$(INSTALL_BIN) ./tyf-update $(1)/usr/libexec/tyf-update
	$(INSTALL_CONF) ./tyfupdate $(1)/etc/config/tyfupdate
	$(INSTALL_DATA) ./acl.json $(1)/usr/share/rpcd/acl.d/luci-app-tyf-update.json
endef

$(eval $(call BuildPackage,luci-app-tyf-update))
