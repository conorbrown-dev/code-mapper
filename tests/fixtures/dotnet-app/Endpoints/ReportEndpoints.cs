using DotnetApp.Data;
using Dapper;
using Microsoft.Data.Sqlite;

namespace DotnetApp.Endpoints;

public static class ReportEndpoints
{
    public static void MapReportEndpoints(this IEndpointRouteBuilder app)
    {
        var group = app.MapGroup("/api/reports");
        group.MapGet("/", GetAll);
        group.MapPost("/{id}/archive", Archive);
    }

    static async Task<IResult> GetAll(AppDbContext db) => Results.Ok(await db.Reports.ToListAsync());

    static async Task<IResult> Archive(int id, IConfiguration config)
    {
        using var conn = new SqliteConnection(config.GetConnectionString("Default"));
        await conn.ExecuteAsync("UPDATE reports SET archived = 1 WHERE id = @id", new { id });
        return Results.NoContent();
    }
}
