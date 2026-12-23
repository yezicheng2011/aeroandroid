package dev.dan.androidsubsystem;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Intent;
import android.content.ComponentName;
import android.content.pm.PackageManager;
import android.content.pm.ResolveInfo;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.drawable.Drawable;
import android.app.NotificationManager;
import android.util.Base64;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

public final class BridgeProvider extends ContentProvider {
    private static final Map<String, String> ICONS = new HashMap<>();
    @Override public boolean onCreate() { return true; }
    @Override public Cursor query(Uri uri, String[] projection, String selection, String[] args, String order) {
        // Explicitly check caller as well as manifest readPermission. Never expose to arbitrary APKs.
        getContext().enforceCallingOrSelfPermission("android.permission.DUMP", "ADB shell only");
        JSONObject result = new JSONObject();
        try {
            String endpoint = uri.getLastPathSegment();
            if ("apps".equals(endpoint)) {
                JSONArray apps = new JSONArray();
                PackageManager pm = getContext().getPackageManager();
                Intent intent = new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER);
                List<ResolveInfo> activities = pm.queryIntentActivities(intent, 0);
                java.util.HashSet<String> seen = new java.util.HashSet<>();
                for (ResolveInfo info : activities) {
                    String pkg = info.activityInfo.packageName;
                    if (!seen.add(pkg)) continue;
                    JSONObject app = new JSONObject();
                    app.put("package", pkg); app.put("label", info.loadLabel(pm).toString());
                    try { app.put("icon", cachedIcon(pm, pkg, info)); }
                    catch (RuntimeException e) { app.put("icon", ""); }
                    apps.put(app);
                }
                result.put("apps", apps);
            } else if ("icon".equals(endpoint)) {
                // Full-size icon for a Mac app bundle; the margin follows the macOS icon grid.
                String pkg = uri.getQueryParameter("package");
                if (pkg == null || !pkg.matches("[A-Za-z][A-Za-z0-9_]*(\\.[A-Za-z0-9_]+)+")) throw new IllegalArgumentException("Invalid package");
                PackageManager pm = getContext().getPackageManager();
                Intent launch = pm.getLaunchIntentForPackage(pkg);
                result.put("icon", png(launch != null ? pm.getActivityIcon(launch) : pm.getApplicationIcon(pkg), 512, 48));
            } else if ("notifications".equals(endpoint)) {
                result.put("notifications", new JSONArray(getContext().getSharedPreferences("bridge", 0).getString("events", "[]")));
            } else if ("widget-providers".equals(endpoint) || "widgets".equals(endpoint)) {
                // Widget services must see this host's UID, after verifying the shell's permission.
                long identity = android.os.Binder.clearCallingIdentity();
                try {
                    if ("widget-providers".equals(endpoint)) result.put("providers", WidgetBridge.providers(getContext()));
                    else result.put("widgets", WidgetBridge.instances(getContext()));
                } finally { android.os.Binder.restoreCallingIdentity(identity); }
            } else if ("status".equals(endpoint)) {
                NotificationManager manager = getContext().getSystemService(NotificationManager.class);
                result.put("notification_access", manager.isNotificationListenerAccessGranted(new ComponentName(getContext(), BridgeNotifications.class)));
            } else { throw new IllegalArgumentException("Unknown endpoint"); }
        } catch (org.json.JSONException e) { throw new IllegalStateException(e);
        } catch (PackageManager.NameNotFoundException e) { throw new IllegalArgumentException("Unknown package"); }
        MatrixCursor cursor = new MatrixCursor(new String[]{"payload"});
        cursor.addRow(new Object[]{Base64.encodeToString(result.toString().getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP)});
        return cursor;
    }
    private static String cachedIcon(PackageManager pm, String pkg, ResolveInfo info) {
        String stamp = pkg;
        try { stamp = pkg + "@" + pm.getPackageInfo(pkg, 0).lastUpdateTime; }
        catch (PackageManager.NameNotFoundException ignored) { }
        synchronized (ICONS) {
            String cached = ICONS.get(stamp);
            if (cached != null) return cached;
        }
        String encoded = png(info.loadIcon(pm), 64, 0);
        synchronized (ICONS) {
            ICONS.put(stamp, encoded);
            if (ICONS.size() > 256) ICONS.clear();
        }
        return encoded;
    }
    private static String png(Drawable icon, int size, int margin) {
        Bitmap bitmap = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
        icon.setBounds(margin, margin, size - margin, size - margin); icon.draw(new Canvas(bitmap));
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        bitmap.compress(Bitmap.CompressFormat.PNG, 100, bytes);
        bitmap.recycle();
        return Base64.encodeToString(bytes.toByteArray(), Base64.NO_WRAP);
    }
    @Override public String getType(Uri uri) { return "application/json"; }
    @Override public android.os.Bundle call(String method, String arg, android.os.Bundle extras) {
        getContext().enforceCallingOrSelfPermission("android.permission.DUMP", "ADB shell only");
        if ("widget-create".equals(method) || "widget-delete".equals(method) || "widget-resize".equals(method) || "widget-info".equals(method)) {
            if (arg == null || arg.length() > 4096) throw new IllegalArgumentException("Invalid widget request");
            long identity = android.os.Binder.clearCallingIdentity();
            try {
                JSONObject request = new JSONObject(arg), response = new JSONObject();
                if ("widget-create".equals(method)) {
                    Object provider = request.get("provider");
                    if (!(provider instanceof String)) throw new IllegalArgumentException("Invalid widget provider");
                    response.put("widget", WidgetBridge.create(getContext(), (String) provider,
                        WidgetBridge.sizeFromRequest(request, "width_dp"), WidgetBridge.sizeFromRequest(request, "height_dp")));
                } else {
                    int id = WidgetBridge.idFromRequest(request);
                    if ("widget-delete".equals(method)) {
                        WidgetBridge.delete(getContext(), id); response.put("deleted", true); response.put("id", id);
                    } else if ("widget-info".equals(method)) response.put("widget", WidgetBridge.info(getContext(), id));
                    else response.put("widget", WidgetBridge.resize(getContext(), id,
                        WidgetBridge.sizeFromRequest(request, "width_dp"), WidgetBridge.sizeFromRequest(request, "height_dp")));
                }
                android.os.Bundle result = new android.os.Bundle();
                result.putBoolean("accepted", true);
                result.putString("payload", Base64.encodeToString(response.toString().getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP));
                return result;
            } catch (org.json.JSONException error) { throw new IllegalArgumentException("Invalid widget request", error);
            } finally { android.os.Binder.restoreCallingIdentity(identity); }
        }
        if ("storage-config".equals(method)) {
            if (arg == null || (!arg.isEmpty() && !arg.matches("[0-9a-f]{64}"))) {
                throw new IllegalArgumentException("Invalid storage credential");
            }
            getContext().getSharedPreferences("bridge", 0).edit().putString("storage_token", arg).commit();
            MacDocumentsProvider.notifyRoots(getContext());
            android.os.Bundle result = new android.os.Bundle();
            result.putBoolean("accepted", true);
            result.putBoolean("configured", !arg.isEmpty());
            return result;
        }
        if (!"commit".equals(method)) throw new UnsupportedOperationException();
        String text = extras == null ? "" : extras.getString("text", "");
        if (text.length() > 8192) throw new IllegalArgumentException("Text too long");
        android.os.Bundle result = new android.os.Bundle();
        result.putBoolean("accepted", BridgeIme.commit(text));
        return result;
    }
    @Override public Uri insert(Uri uri, ContentValues values) { throw new UnsupportedOperationException(); }
    @Override public int update(Uri uri, ContentValues values, String selection, String[] args) { throw new UnsupportedOperationException(); }
    @Override public int delete(Uri uri, String selection, String[] args) { throw new UnsupportedOperationException(); }
}
