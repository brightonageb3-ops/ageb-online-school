package org.ageb.school;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.widget.Button;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

/** A native Android entry point; the existing secure school portal handles all account data. */
public final class MainActivity extends Activity {
    private static final String SCHOOL = "https://ageb-online-school.onrender.com";
    private static final int NAVY = Color.rgb(16,59,114);
    private static final int GREEN = Color.rgb(23,108,81);
    private static final int MUTED = Color.rgb(72,92,113);
    private static final int BACKGROUND = Color.rgb(240,245,250);
    private int dp(float n) { return Math.round(n * getResources().getDisplayMetrics().density); }

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(BACKGROUND);
        scroll.setFillViewport(true);
        scroll.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(insets.getSystemWindowInsetLeft(), insets.getSystemWindowInsetTop(),
                    insets.getSystemWindowInsetRight(), insets.getSystemWindowInsetBottom());
            return insets;
        });
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        content.setGravity(Gravity.CENTER_HORIZONTAL);
        content.setPadding(dp(24),dp(32),dp(24),dp(28));
        scroll.addView(content, new ScrollView.LayoutParams(-1,-2));
        ImageView logo = new ImageView(this);
        logo.setImageResource(R.drawable.ageb_logo);
        logo.setScaleType(ImageView.ScaleType.FIT_CENTER);
        logo.setContentDescription("AGEB Online School official emblem");
        content.addView(logo,new LinearLayout.LayoutParams(dp(112),dp(112)));
        addText(content,"AGEB ONLINE SCHOOL",25,NAVY,true,18);
        addText(content,"Education Without Limits.",16,GREEN,true,5);
        addText(content,"Your school, wherever you are",17,MUTED,false,22);
        addButton(content,"Open school portal",SCHOOL+"/dashboard",true);
        addButton(content,"Open timetable",SCHOOL+"/timetable",false);
        addButton(content,"Virtual classrooms",SCHOOL+"/classrooms",false);
        addButton(content,"Tuition and payments",SCHOOL+"/tuition/payments",false);
        addButton(content,"Learning resources",SCHOOL+"/library",false);
        addButton(content,"Partner school portal",SCHOOL+"/partners",false);
        addButton(content,"View school website",SCHOOL+"/",false);
        addButton(content,"Register a learner",SCHOOL+"/register",false);
        addButton(content,"Explore programmes",SCHOOL+"/courses",false);
        addButton(content,"Contact school on WhatsApp","https://wa.me/256769793990",false);
        addText(content,"Your secure browser opens the school portal. Sign in with your existing AGEB account. Your permissions determine which pages you can use. Live video opens in your browser or Google Meet; internet access is required. This app does not store passwords or learner records.",14,MUTED,false,20);
        addText(content,"Kira-Kito, Wakiso District, Uganda",13,MUTED,false,18);
        setContentView(scroll);
        scroll.requestApplyInsets();
    }
    private void addText(LinearLayout content,String label,int sp,int color,boolean bold,int top) {
        TextView view = new TextView(this);
        view.setText(label);
        view.setTextSize(sp);
        view.setTextColor(color);
        view.setGravity(Gravity.CENTER);
        if (bold) view.setTypeface(Typeface.DEFAULT,Typeface.BOLD);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1,-2);
        params.topMargin=dp(top);
        content.addView(view,params);
    }
    private void addButton(LinearLayout content,String title,String url,boolean primary) {
        Button button = new Button(this);
        button.setText(title);
        button.setAllCaps(false);
        button.setTextSize(16);
        button.setTextColor(primary?Color.WHITE:NAVY);
        button.setTypeface(Typeface.DEFAULT,Typeface.BOLD);
        button.setMinHeight(dp(54));
        button.setPadding(dp(16),dp(12),dp(16),dp(12));
        GradientDrawable background = new GradientDrawable();
        background.setCornerRadius(dp(12));
        background.setColor(primary?NAVY:Color.WHITE);
        if (!primary) background.setStroke(dp(1),Color.rgb(202,216,229));
        button.setBackground(background);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(-1,-2);
        params.topMargin=dp(12);
        content.addView(button,params);
        button.setOnClickListener(v -> openPortal(url));
    }
    private void openPortal(String url) {
        // URLs are fixed school links, not incoming or user-supplied values.
        try { startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url))); }
        catch (ActivityNotFoundException e) {
            Toast.makeText(this,"Install or enable a web browser to open AGEB Online School.",Toast.LENGTH_LONG).show();
        }
    }
}
