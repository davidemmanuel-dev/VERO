package dev.vero.phone;

import android.app.job.JobInfo;
import android.app.job.JobParameters;
import android.app.job.JobScheduler;
import android.app.job.JobService;
import android.content.ComponentName;
import android.content.Context;

/** Sends what is waiting when there is a network: retries, and a hello every hour. */
public class SendJob extends JobService {
    private static final int RETRY = 1;
    private static final int HOURLY = 2;

    static void retrySoon(Context c) {
        JobScheduler s = c.getSystemService(JobScheduler.class);
        if (s.getPendingJob(RETRY) != null) return;
        s.schedule(
                new JobInfo.Builder(RETRY, new ComponentName(c, SendJob.class))
                        .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                        .setMinimumLatency(60_000)
                        .setBackoffCriteria(60_000, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
                        .build());
    }

    static void everyHour(Context c) {
        JobScheduler s = c.getSystemService(JobScheduler.class);
        if (s.getPendingJob(HOURLY) != null) return;
        s.schedule(
                new JobInfo.Builder(HOURLY, new ComponentName(c, SendJob.class))
                        .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                        .setPeriodic(60 * 60_000L)
                        .build());
    }

    static void stop(Context c) {
        c.getSystemService(JobScheduler.class).cancelAll();
    }

    @Override
    public boolean onStartJob(JobParameters params) {
        new Thread(
                        () -> {
                            boolean ok = Vero.flush(new Store(this));
                            jobFinished(params, !ok && params.getJobId() == RETRY);
                        })
                .start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        return params.getJobId() == RETRY;
    }
}
