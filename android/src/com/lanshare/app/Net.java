package com.lanshare.app;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.NetworkInterface;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Enumeration;
import java.util.List;

/** The addresses other devices can use to reach this phone. */
final class Net {
    private Net() {
    }

    private static final class Found implements Comparable<Found> {
        final String ip;
        final String label;
        final int rank;
        final int prefix;

        Found(String ip, String label, int rank, int prefix) {
            this.ip = ip;
            this.label = label;
            this.rank = rank;
            this.prefix = prefix;
        }

        @Override
        public int compareTo(Found other) {
            return rank != other.rank ? rank - other.rank : ip.compareTo(other.ip);
        }
    }

    /** [{ip, label, prefix}] with Wi-Fi first, then hotspot, then anything else that looks like a local network. */
    static JSONArray addresses(Context context) {
        List<Found> found = new ArrayList<Found>();
        List<String> mobile = mobileInterfaces(context);
        try {
            Enumeration<NetworkInterface> interfaces = NetworkInterface.getNetworkInterfaces();
            while (interfaces != null && interfaces.hasMoreElements()) {
                NetworkInterface face = interfaces.nextElement();
                if (face.isUp() && !face.isLoopback() && !mobile.contains(face.getName())) {
                    for (InterfaceAddress address : face.getInterfaceAddresses()) {
                        add(found, face.getName(), address.getAddress(), address.getNetworkPrefixLength());
                    }
                }
            }
        } catch (Exception ignored) {
            // fall back to what Android's connectivity service knows
        }
        try {
            ConnectivityManager manager = (ConnectivityManager) context.getApplicationContext()
                    .getSystemService(Context.CONNECTIVITY_SERVICE);
            if (manager != null) {
                for (Network network : manager.getAllNetworks()) {
                    LinkProperties properties = manager.getLinkProperties(network);
                    if (properties == null || properties.getInterfaceName() == null || mobile.contains(properties.getInterfaceName())) {
                        continue;
                    }
                    for (LinkAddress address : properties.getLinkAddresses()) {
                        add(found, properties.getInterfaceName(), address.getAddress(), address.getPrefixLength());
                    }
                }
            }
        } catch (Exception ignored) {
            // no extra addresses
        }
        Collections.sort(found);
        JSONArray out = new JSONArray();
        List<String> seen = new ArrayList<String>();
        for (Found item : found) {
            if (seen.contains(item.ip)) {
                continue;
            }
            seen.add(item.ip);
            try {
                out.put(new JSONObject().put("ip", item.ip).put("label", item.label).put("prefix", item.prefix));
            } catch (JSONException ignored) {
                // constant keys cannot fail
            }
        }
        return out;
    }

    /**
     * Names of the interfaces Android says carry mobile data. Their addresses belong to the carrier, not to a local
     * network, so they are never offered and never scanned, whatever the interface is called.
     */
    private static List<String> mobileInterfaces(Context context) {
        List<String> names = new ArrayList<String>();
        try {
            ConnectivityManager manager = (ConnectivityManager) context.getApplicationContext()
                    .getSystemService(Context.CONNECTIVITY_SERVICE);
            if (manager != null) {
                for (Network network : manager.getAllNetworks()) {
                    NetworkCapabilities capabilities = manager.getNetworkCapabilities(network);
                    LinkProperties properties = manager.getLinkProperties(network);
                    if (capabilities != null && properties != null && properties.getInterfaceName() != null
                            && capabilities.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)
                            && !capabilities.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) {
                        names.add(properties.getInterfaceName());
                    }
                }
            }
        } catch (Exception ignored) {
            // the interface names checked in add() still catch the usual mobile data interfaces
        }
        return names;
    }

    private static void add(List<Found> into, String name, InetAddress address, int prefix) {
        if (!(address instanceof Inet4Address) || address.isLoopbackAddress() || address.isLinkLocalAddress()
                || address.isAnyLocalAddress() || address.isMulticastAddress()) {
            return;
        }
        String face = name == null ? "" : name.toLowerCase();
        String label;
        int rank;
        if (face.startsWith("wlan") || face.startsWith("wifi")) {
            label = "Wi-Fi";
            rank = 0;
        } else if (face.startsWith("ap") || face.startsWith("swlan") || face.startsWith("softap")) {
            label = "Hotspot";
            rank = 1;
        } else if (face.startsWith("eth") || face.startsWith("usb") || face.startsWith("rndis")) {
            label = "Cable";
            rank = 2;
        } else if (face.startsWith("rmnet") || face.startsWith("r_rmnet") || face.startsWith("ccmni") || face.startsWith("ccinet")
                || face.startsWith("pdp") || face.startsWith("qmi") || face.startsWith("seth") || face.startsWith("wwan")
                || face.startsWith("epdg") || face.startsWith("tun") || face.startsWith("ppp") || face.startsWith("dummy")
                || face.startsWith("v4-") || face.startsWith("clat") || face.startsWith("ifb") || face.startsWith("p2p")
                || face.startsWith("lo")) {
            return;                          // mobile data and VPN addresses are not reachable from the local network
        } else {
            label = "Network";
            rank = 3;
        }
        into.add(new Found(address.getHostAddress(), label, rank, prefix >= 8 && prefix <= 30 ? prefix : 24));
    }
}
