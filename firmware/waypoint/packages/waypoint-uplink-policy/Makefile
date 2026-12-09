include $(TOPDIR)/rules.mk

PKG_NAME:=waypoint-uplink-policy
PKG_VERSION:=1
PKG_RELEASE:=1
PKG_LICENSE:=Apache-2.0

include $(INCLUDE_DIR)/package.mk

define Package/waypoint-uplink-policy
  SECTION:=net
  CATEGORY:=Network
  TITLE:=Waypoint Ethernet and cellular failover policy
  DEPENDS:=+mwan3-nft +modemmanager +ip-full +jsonfilter +jshn +odhcpd-ipv6only
endef

define Build/Compile
endef

define Package/waypoint-uplink-policy/install
	$(INSTALL_DIR) $(1)/usr/libexec $(1)/etc/init.d
	$(INSTALL_BIN) ./files/usr/libexec/* $(1)/usr/libexec/
	$(INSTALL_BIN) ./files/etc/init.d/* $(1)/etc/init.d/
	$(INSTALL_DIR) $(1)/usr/share/nftables.d/table-post
	$(INSTALL_DATA) ./files/usr/share/nftables.d/table-post/* $(1)/usr/share/nftables.d/table-post/
endef

$(eval $(call BuildPackage,waypoint-uplink-policy))
