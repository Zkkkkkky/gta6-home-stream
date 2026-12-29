package cn.home.streamgateway;

import android.content.ContentProvider;
import android.content.ContentValues;
import android.database.Cursor;
import android.database.MatrixCursor;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.provider.OpenableColumns;
import java.io.File;
import java.io.FileNotFoundException;
import java.util.ArrayList;

/** The installer receives read permission for one verified private APK only. */
public final class UpdateProvider extends ContentProvider {
    static final Uri URI = Uri.parse("content://cn.home.streamgateway.updates/GTA6-Home.apk");
    static final String TYPE = "application/vnd.android.package-archive";

    private File apk() { return new File(getContext().getCacheDir(), "updates/update.apk"); }
    @Override public boolean onCreate() { return true; }
    @Override public String getType(Uri uri) { return URI.equals(uri) ? TYPE : null; }
    @Override public ParcelFileDescriptor openFile(Uri uri, String mode) throws FileNotFoundException {
        if (!URI.equals(uri) || !"r".equals(mode)) throw new FileNotFoundException();
        return ParcelFileDescriptor.open(apk(), ParcelFileDescriptor.MODE_READ_ONLY);
    }
    @Override public Cursor query(Uri uri, String[] columns, String where, String[] args, String sort) {
        if (!URI.equals(uri)) throw new IllegalArgumentException();
        if (columns == null) columns = new String[]{OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE};
        ArrayList<String> names = new ArrayList<>();
        ArrayList<Object> row = new ArrayList<>();
        for (String column : columns) {
            if (OpenableColumns.DISPLAY_NAME.equals(column)) {
                names.add(column);
                row.add("GTA6-Home.apk");
            } else if (OpenableColumns.SIZE.equals(column)) {
                names.add(column);
                row.add(apk().length());
            }
        }
        MatrixCursor cursor = new MatrixCursor(names.toArray(new String[0]), 1);
        cursor.addRow(row);
        return cursor;
    }
    @Override public int delete(Uri uri, String where, String[] args) { throw new UnsupportedOperationException(); }
    @Override public Uri insert(Uri uri, ContentValues values) { throw new UnsupportedOperationException(); }
    @Override public int update(Uri uri, ContentValues values, String where, String[] args) { throw new UnsupportedOperationException(); }
}
