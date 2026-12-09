include $(TOPDIR)/rules.mk

LUCI_TITLE:=LuCI Uplink Manager
LUCI_DESCRIPTION:=Adapter WAN/LAN roles, uplink discovery, priority, health checks and Wi-Fi controls using native LuCI APIs
LUCI_DEPENDS:=+luci-base +mwan3-nft +luci-app-mwan3-nft +rpcd-mod-file +rpcd-mod-iwinfo
LUCI_PKGARCH:=all
PKG_LICENSE:=GPL-2.0-only
PKG_VERSION:=0.4.0
PKG_RELEASE:=3

include $(TOPDIR)/feeds/luci/luci.mk

# Runtime requires an existing compatible mwan3 backend. Do not pull a legacy
# backend into a native nftables installation through automatic dependencies.

# call BuildPackage - OpenWrt buildroot signature
