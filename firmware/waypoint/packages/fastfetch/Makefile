include $(TOPDIR)/rules.mk

PKG_NAME:=fastfetch
PKG_VERSION:=2.72.0
PKG_RELEASE:=1
PKG_SOURCE:=$(PKG_NAME)-$(PKG_VERSION).tar.gz
PKG_SOURCE_URL:=https://codeload.github.com/fastfetch-cli/fastfetch/tar.gz/refs/tags/$(PKG_VERSION)?
PKG_HASH:=7d5964e7e91a2bc04725cf8fb7f4b0481d528e797dbf2ef60a095cc1b82123e7
PKG_LICENSE:=MIT
PKG_LICENSE_FILES:=LICENSE
PKG_BUILD_PARALLEL:=1

include $(INCLUDE_DIR)/package.mk
include $(INCLUDE_DIR)/cmake.mk

define Package/fastfetch
  SECTION:=utils
  CATEGORY:=Utilities
  TITLE:=Fast system information for Waypoint
  URL:=https://github.com/fastfetch-cli/fastfetch
  DEPENDS:=+libpthread +libstdcpp
endef

define Package/fastfetch/description
  System, CPU, memory, disk and network information with terminal logos.
  Built for a headless musl router, without desktop or GPU library detection.
endef

CMAKE_OPTIONS += \
	-DCMAKE_BUILD_TYPE=MinSizeRel \
	-DIS_MUSL=ON \
	-DSET_TWEAK=OFF \
	-DBUILD_FLASHFETCH=OFF \
	-DBUILD_TESTS=OFF \
	-DENABLE_LTO=OFF \
	-DENABLE_IMAGE_LOGO=OFF \
	-DENABLE_SYSTEM_YYJSON=OFF \
	-DENABLE_VULKAN=OFF \
	-DENABLE_WAYLAND=OFF \
	-DENABLE_XCB_RANDR=OFF \
	-DENABLE_XRANDR=OFF \
	-DENABLE_DRM=OFF \
	-DENABLE_VADRM=OFF \
	-DENABLE_VAX11=OFF \
	-DENABLE_VDPAU=OFF \
	-DENABLE_GIO=OFF \
	-DENABLE_DCONF=OFF \
	-DENABLE_EET=OFF \
	-DENABLE_DBUS=OFF \
	-DENABLE_SQLITE3=OFF \
	-DENABLE_RPM=OFF \
	-DENABLE_EGL=OFF \
	-DENABLE_GLX=OFF \
	-DENABLE_OPENCL=OFF \
	-DENABLE_FREETYPE=OFF \
	-DENABLE_ELF=OFF \
	-DENABLE_ZLIB=OFF \
	-DENABLE_LUA=OFF \
	-DENABLE_LIBZFS=OFF \
	-DDEFAULT_STRUCTURE="Title:Separator:OS:Host:Kernel:Uptime:Packages:Shell:CPU:CPUUsage:Memory:Swap:Disk:LocalIp:Break:Colors"

define Package/fastfetch/install
	$(INSTALL_DIR) $(1)/usr/bin
	$(INSTALL_BIN) $(PKG_INSTALL_DIR)/usr/bin/fastfetch $(1)/usr/bin/
endef

$(eval $(call BuildPackage,fastfetch))
