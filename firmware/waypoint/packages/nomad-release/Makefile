include $(TOPDIR)/rules.mk

PKG_NAME:=nomad-release
PKG_VERSION:=1
PKG_RELEASE:=1
PKG_LICENSE:=Apache-2.0

include $(INCLUDE_DIR)/package.mk

define Package/nomad-release
  SECTION:=base
  CATEGORY:=Base system
  TITLE:=Nomad firmware identification
endef

define Build/Compile
endef

define Package/nomad-release/install
	$(INSTALL_DIR) $(1)/etc
	$(INSTALL_DATA) ./files/nomad-release $(1)/etc/nomad-release
endef

$(eval $(call BuildPackage,nomad-release))
