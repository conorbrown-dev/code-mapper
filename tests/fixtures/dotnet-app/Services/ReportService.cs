using DotnetApp.Data;
using DotnetApp.Models;
using Microsoft.EntityFrameworkCore;

namespace DotnetApp.Services;

public class ReportService : IReportService
{
    private readonly AppDbContext _db;
    private readonly ILogger<ReportService> _log;

    public ReportService(AppDbContext db, ILogger<ReportService> log)
    {
        _db = db;
        _log = log;
    }

    /// <summary>Every report, newest first.</summary>
    public async Task<List<Report>> AllAsync() =>
        await _db.Reports.Include(r => r.Thruster).OrderByDescending(r => r.Id).ToListAsync();

    public Task<Report?> FindAsync(int id) => _db.Reports.FirstOrDefaultAsync(r => r.Id == id);

    public Task<int> CountAsync() => _db.Reports.CountAsync();

    public async Task AddAsync(Report report)
    {
        _db.Reports.Add(report);
        await _db.SaveChangesAsync();
        _log.LogInformation("Saved report {Title}", Normalize(report.Title));
    }

    private static string Normalize(string s) => s.Trim();
}
