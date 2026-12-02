using DotnetApp.Models;
namespace DotnetApp.Services;

public interface IReportService
{
    Task<List<Report>> AllAsync();
    Task<Report?> FindAsync(int id);
    Task<int> CountAsync();
    Task AddAsync(Report report);
}
